"""Tự kiểm phần Dữ liệu (vùng 5) trên hệ đang chạy. In kết quả thật để lưu vào evidence/.

    python scripts/verify_data.py cp1 | cp2 | cp3 | docs | all

Không hardcode ID: khách để thử được chọn bằng SQL lúc chạy; khách tạm được tạo rồi xóa.
Thoát mã 1 nếu có kiểm tra rớt.
"""
import base64
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAILED = []


def env():
    out = {}
    with open(os.path.join(ROOT, ".env"), encoding="utf-8") as f:
        for line in f:
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.rstrip("\n").split("=", 1)
                out[k.strip()] = v.strip()
    return out


ENV = env()


def check(name, ok, detail=""):
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" | {detail}" if detail else ""))
    if not ok:
        FAILED.append(name)
    return ok


def sh(*args, stdin=None):
    from stack import compose_cmd  # cùng danh sách file compose + profile với make up
    r = subprocess.run(compose_cmd(*args), cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", input=stdin)
    return r.returncode, (r.stdout + r.stderr).strip()


def sql(query):
    code, out = sh("exec", "-T", "postgres", "psql", "-U", "postgres", "-d", "capstone", "-tAX",
                   "-v", "ON_ERROR_STOP=1", "-c", query)
    if code:
        raise RuntimeError(out)
    return out


def http(method, url, body=None, headers=None):
    req = urllib.request.Request(url, method=method, headers=headers or {},
                                 data=json.dumps(body).encode() if body is not None else None)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            raw = r.read()
            return r.status, json.loads(raw) if raw[:1] in (b"{", b"[") else raw.decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")[:500]


PIPE = "http://127.0.0.1:28116"
AUTH = {"Authorization": f"Bearer {ENV.get('PIPELINE_TOKEN', '')}"}


def pipe(path, method="GET", body=None):
    return http(method, PIPE + path, body, AUTH)


def wait(desc, fn, timeout=240, every=5):
    start = time.time()
    while time.time() - start < timeout:
        value = fn()
        if value:
            return value, round(time.time() - start, 1)
        time.sleep(every)
    return None, round(time.time() - start, 1)


def gold_version():
    code, body = pipe("/publication")
    return body["gold_version"] if code == 200 else None


def fact(account_id):
    code, body = pipe(f"/facts/{account_id}")
    return body if code == 200 else None


# ------------------------------------------------------------------ CP1
def cp1():
    print("## CP1 · phần vùng 5: Postgres, kho S3 (RustFS), Qdrant")
    check("postgres pg_isready", sh("exec", "-T", "postgres", "pg_isready", "-U", "postgres")[0] == 0)
    check("extension vector", sql("select count(*) from pg_extension where extname='vector'") == "1")
    check("wal_level=logical", sql("show wal_level") == "logical")
    secret = ENV["MINIO_ROOT_PASSWORD"]
    code, out = sh("exec", "-T", "minio", "curl", "-fsS", "--aws-sigv4", "aws:amz:us-east-1:s3",
                   "--user", f"lakeadmin:{secret}", "http://localhost:9000/")
    buckets = sorted(b.split("</Name>")[0] for b in out.split("<Name>")[1:])
    check("kho S3 có 3 bucket lake/artifacts/langfuse", {"lake", "artifacts", "langfuse"} <= set(buckets), str(buckets))
    code, _ = http("GET", "http://127.0.0.1:28107/collections")
    check("Qdrant từ chối khi thiếu api-key", code == 401, f"HTTP {code}")
    code, _ = http("GET", "http://127.0.0.1:28107/collections", headers={"api-key": ENV["QDRANT_API_KEY"]})
    check("Qdrant nhận khi có api-key", code == 200, f"HTTP {code}")


# ------------------------------------------------------------------ CP2
TOPICS = {"vin.crm.accounts": "crm.accounts", "vin.erp.orders": "erp.orders", "vin.erp.credit_requests": "erp.credit_requests"}


def end_offset(topic):
    code, out = sh("exec", "-T", "kafka", "/opt/kafka/bin/kafka-get-offsets.sh", "--bootstrap-server",
                   "localhost:9092", "--topic", topic)
    return int(out.strip().splitlines()[-1].split(":")[-1]) if code == 0 and out else -1


def topic_messages(topic):
    code, out = sh("exec", "-T", "kafka", "/opt/kafka/bin/kafka-console-consumer.sh", "--bootstrap-server",
                   "localhost:9092", "--topic", topic, "--from-beginning", "--timeout-ms", "8000",
                   "--property", "print.key=true", "--property", "key.separator=\t")
    return [l for l in out.splitlines() if l.startswith("{")]


def cp2():
    print("## CP2 · CDC: Debezium -> Kafka")
    code, st = http("GET", "http://127.0.0.1:28115/connectors/vin-cdc/status")
    ok = code == 200 and st["connector"]["state"] == "RUNNING" and all(t["state"] == "RUNNING" for t in st["tasks"])
    check("connector vin-cdc RUNNING", ok, json.dumps(st)[:200] if code == 200 else f"HTTP {code}")
    code, topics = sh("exec", "-T", "kafka", "/opt/kafka/bin/kafka-topics.sh", "--bootstrap-server", "localhost:9092", "--list")
    check("có 3 topic vin.*", all(t in topics.split() for t in TOPICS), " ".join(t for t in topics.split() if t.startswith("vin.")))
    for topic, table in TOPICS.items():
        snap = sum('"op":"r"' in m for m in topic_messages(topic))
        rows = int(sql(f"select count(*) from {table}"))
        check(f"snapshot {topic} >= số dòng nguồn", snap >= rows, f"op=r: {snap}, nguồn: {rows}")
    acc = sql("select id || '|' || credit_vnd from crm.accounts where status='active' order by updated_at desc, id limit 1")
    acc_id, credit = acc.split("|")
    before = end_offset("vin.crm.accounts")
    t0 = time.time()
    sql(f"update crm.accounts set credit_vnd = credit_vnd where id = '{acc_id}'")  # không đổi giá trị, vẫn sinh sự kiện u
    _, secs = wait("event", lambda: end_offset("vin.crm.accounts") > before, timeout=60, every=0.5)
    check("sửa crm.accounts -> có sự kiện trong topic", end_offset("vin.crm.accounts") > before,
          f"khách {acc_id}, sau {round(time.time() - t0, 1)} s")
    # Khách tạm có đơn: xóa -> có op=d ở cả accounts và orders (ON DELETE CASCADE)
    tmp = temp_account_id()
    oid = temp_order_id()
    sql(f"insert into crm.accounts(id,display_name,region,segment,status,credit_vnd) values ('{tmp}','Khách kiểm thử CP2','Tây Nguyên','sme','active',100000000)")
    sql(f"insert into erp.orders(id,account_id,amount_vnd,status) values ('{oid}','{tmp}',5000000,'paid')")
    time.sleep(3)
    sql(f"delete from crm.accounts where id='{tmp}'")
    time.sleep(5)
    d_acc = any(f'"id":"{tmp}"' in m and '"op":"d"' in m for m in topic_messages("vin.crm.accounts"))
    d_ord = any(f'"id":"{oid}"' in m and '"op":"d"' in m for m in topic_messages("vin.erp.orders"))
    check("xóa khách có đơn -> op=d ở cả accounts và orders", d_acc and d_ord, f"{tmp}: {d_acc}, {oid}: {d_ord}")


def temp_account_id():
    return "C-" + sql("select coalesce(max(substr(id,3)::bigint),1000) + 900000 from crm.accounts")


def temp_order_id():
    return "O-" + sql("select coalesce(max(substr(id,3)::bigint),0) + 900000 from erp.orders")


# ------------------------------------------------------------------ CP3
AF = "http://127.0.0.1:28102/api/v1"
AF_AUTH = {"Authorization": "Basic " + base64.b64encode(f"admin:{ENV.get('AIRFLOW_ADMIN_PASSWORD', '')}".encode()).decode()}


def task_states_since(since_iso, dag="day28_data_pipeline"):
    """Các lượt DAG bắt đầu sau since_iso: [{task_id: state}]."""
    code, runs = http("GET", f"{AF}/dags/{dag}/dagRuns?order_by=-execution_date&limit=10", headers=AF_AUTH)
    out = []
    for run in (runs.get("dag_runs", []) if code == 200 else []):
        if (run.get("start_date") or "") < since_iso:
            continue
        code, tis = http("GET", f"{AF}/dags/{dag}/dagRuns/{run['dag_run_id']}/taskInstances", headers=AF_AUTH)
        if code == 200:
            out.append({t["task_id"]: t["state"] for t in tis["task_instances"]}
                       | {t["task_id"] + "#try": t["try_number"] for t in tis["task_instances"]})
    return out


def cp3():
    print("## CP3 · Lakehouse + Airflow (5 bài tự kiểm)")
    # bọc trong tuple: Delta version đầu tiên là 0, không được coi là "chưa công bố"
    got, secs = wait("publication", lambda: (lambda v: (v,) if v is not None else None)(gold_version()), timeout=300)
    v0 = got[0] if got else None
    check("Gold đã được công bố", v0 is not None, f"gold_version={v0}, chờ {secs} s")
    if v0 is None:
        return

    # 1. Sửa nguồn -> gold_version tăng, /facts đổi
    acc_id, credit, cap = sql("""select id, credit_vnd, case segment when 'sme' then 400000000 when 'mid' then 2000000000
        else 10000000000 end from crm.accounts where status='active' order by id limit 1""").split("|")
    new_credit = int(credit) - 10_000_000 if int(credit) >= 20_000_000 else int(credit) + 10_000_000
    sql(f"update crm.accounts set credit_vnd={new_credit} where id='{acc_id}'")
    f, secs = wait("facts", lambda: (lambda x: x if x and x["credit_vnd"] == new_credit else None)(fact(acc_id)))
    check("1. sửa nguồn -> gold_version tăng, /facts đổi", bool(f) and f["gold_version"] > v0,
          f"{acc_id}: credit {credit} -> {new_credit}, gold_version {v0} -> {f and f['gold_version']}, sau {secs} s")

    # 2. Vượt trần -> contract_check đỏ, Gold không đổi, có quarantine; sửa lại -> công bố
    sme = sql("select id || '|' || credit_vnd from crm.accounts where segment='sme' and status='active' order by id limit 1")
    sme_id, sme_credit = sme.split("|")
    v1 = gold_version()
    since = datetime.now(timezone.utc).isoformat()
    sql(f"update crm.accounts set credit_vnd=500000000 where id='{sme_id}'")  # trần sme 400 triệu
    runs, secs = wait("contract fail", lambda: [r for r in task_states_since(since) if r.get("contract_check") == "failed"])
    run = runs[0] if runs else {}
    check("2a. vượt trần -> contract_check failed (422 không retry: try_number=1), silver_to_gold upstream_failed",
          run.get("contract_check") == "failed" and run.get("contract_check#try") == 1
          and run.get("silver_to_gold") == "upstream_failed",
          f"{sme_id} credit=500000000: {run}, sau {secs} s")
    check("2b. Gold giữ nguyên phiên bản đã công bố", gold_version() == v1, f"gold_version={gold_version()}")
    code, out = sh("exec", "-T", "pipeline", "python", "-c",
                   "from app.main import lake; print(len(lake().list_json('quarantine/silver')))")
    check("2c. có bản ghi quarantine", code == 0 and out.strip().isdigit() and int(out.strip()) > 0, f"{out.strip()} file")
    # Sửa về giá trị hợp lệ KHÁC giá trị cũ: nếu trả đúng giá trị cũ thì Gold giống bản đã công bố
    # và (đúng thiết kế) không tạo version mới.
    sql(f"update crm.accounts set credit_vnd=400000000 where id='{sme_id}'")
    f, secs = wait("republish", lambda: (lambda x: x if x and x["credit_vnd"] == 400000000 and x["gold_version"] > v1 else None)(fact(sme_id)))
    check("2d. sửa lại (= trần 400 triệu) -> DAG xanh, Gold công bố lại", bool(f),
          f"gold_version {v1} -> {f and f['gold_version']}, sau {secs} s")
    sql(f"update crm.accounts set credit_vnd={sme_credit} where id='{sme_id}'")  # trả lại giá trị ban đầu

    # 4. Thêm khách mới -> xuất hiện trong Gold ; 3. xóa khách có đơn -> biến mất khỏi Gold và serving
    tmp, oid = temp_account_id(), temp_order_id()
    sql(f"insert into crm.accounts(id,display_name,region,segment,status,credit_vnd) values ('{tmp}','Khách kiểm thử CP3','Tây Nguyên','sme','active',120000000)")
    sql(f"insert into erp.orders(id,account_id,amount_vnd,status) values ('{oid}','{tmp}',7000000,'confirmed')")
    f, secs = wait("new", lambda: (lambda x: x if x and x["confirmed_total_vnd"] == 7000000 else None)(fact(tmp)))
    check("4. thêm khách mới -> có trong Gold", bool(f), f"{tmp}: {f and {k: f[k] for k in ('credit_vnd', 'confirmed_orders', 'confirmed_total_vnd')}}, sau {secs} s")
    since = datetime.now(timezone.utc).isoformat()
    sql(f"delete from crm.accounts where id='{tmp}'")
    gone, secs = wait("gone", lambda: fact(tmp) is None and sql(f"select count(*) from serving.account_features where account_id='{tmp}'") == "0")
    contract_fails = [r for r in task_states_since(since) if r.get("contract_check") == "failed"]
    check("3. xóa khách có đơn -> mất khỏi Gold và serving, contract không fail oan", bool(gone) and not contract_fails,
          f"{tmp}: sau {secs} s, số lượt contract fail: {len(contract_fails)}")

    # 5. Replay: chạy bronze 2 lần -> số dòng không đổi; gold chạy lại -> không tạo version mới
    rows = lambda: {t["table"]: t["rows"] for t in pipe("/tables")[1]["tables"]}["bronze/cdc"]
    r0 = rows()
    b1 = pipe("/steps/bronze", "POST", {"airflow_run_id": "verify-replay-1"})[1]
    b2 = pipe("/steps/bronze", "POST", {"airflow_run_id": "verify-replay-2"})[1]
    g = [pipe("/steps/gold", "POST", {"airflow_run_id": f"verify-gold-{i}"})[1] for i in (1, 2)]
    check("5. chạy bronze 2 lần -> số dòng không đổi", rows() == r0 and b1["new_events"] == 0 and b2["new_events"] == 0,
          f"bronze/cdc {r0} -> {rows()} dòng")
    check("5b. chạy gold lại -> không tạo version mới", not g[0]["changed"] and not g[1]["changed"],
          f"gold/account_facts version {g[1]['gold_version']}")
    sql(f"update crm.accounts set credit_vnd={credit} where id='{acc_id}'")  # trả lại giá trị ban đầu


# ------------------------------------------------------------------ docs
def search(query, role):
    code, out = sh("exec", "-T", "pipeline", "python", "-m", "app.cli", query, role)
    return json.loads(out) if code == 0 else out


def docs():
    print("## CP3 · Tài liệu -> Qdrant")
    with open(os.path.join(ROOT, "data", "documents", "documents.json"), encoding="utf-8") as f:
        source = json.load(f)
    code, col = http("GET", "http://127.0.0.1:28107/collections/docs", headers={"api-key": ENV["QDRANT_API_KEY"]})
    info = col.get("result", {}) if code == 200 else {}
    size = info.get("config", {}).get("params", {}).get("vectors", {}).get("size")
    check("collection docs 384 chiều, đủ tài liệu", size == 384 and info.get("points_count") == len(source),
          f"size={size}, points={info.get('points_count')}, nguồn={len(source)}")
    hits = search("Ai được phê duyệt hạn mức tín dụng?", "viewer")
    check("tìm 'Ai được phê duyệt hạn mức tín dụng?' -> tài liệu tín dụng đứng đầu",
          isinstance(hits, list) and hits and hits[0]["doc_id"].startswith("DOC-CREDIT"),
          json.dumps(hits[:3], ensure_ascii=False) if isinstance(hits, list) else hits)
    analyst_only = {d["id"] for d in source if d["min_role"] != "viewer"}
    probe = "Hướng dẫn thẩm định tín dụng nội bộ chấm điểm"
    as_viewer = search(probe, "viewer")
    as_analyst = search(probe, "analyst")
    leaked = [h["doc_id"] for h in as_viewer if h["doc_id"] in analyst_only] if isinstance(as_viewer, list) else ["lỗi"]
    seen = [h["doc_id"] for h in as_analyst if h["doc_id"] in analyst_only] if isinstance(as_analyst, list) else []
    check("viewer không thấy tài liệu min_role cao hơn; analyst thấy", not leaked and bool(seen),
          f"viewer lộ: {leaked}, analyst thấy: {seen}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    what = sys.argv[1] if len(sys.argv) > 1 else "all"
    print(f"# verify_data.py {what} — chạy lúc {datetime.now(timezone.utc).isoformat(timespec='seconds')}")
    for name, fn in (("cp1", cp1), ("cp2", cp2), ("cp3", cp3), ("docs", docs)):
        if what in (name, "all"):
            fn()
            print()
    print(f"KẾT QUẢ: {'ĐẠT' if not FAILED else 'RỚT: ' + ', '.join(FAILED)}")
    sys.exit(1 if FAILED else 0)
