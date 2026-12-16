"""make verify: tự kiểm từng chặng CP1-CP7 (guides/PHASES.md) trên hệ đang chạy, ghi evidence/cpN-<tên>-<UTC>.txt.

  python scripts/verify.py [cp1 cp2 ... cp7] [--chaos]
Bước cần khóa LLM chỉ chạy khi .llm.env có LLM_API_KEY; nếu không ghi "SKIPPED: thiếu key", không giả kết quả.
--chaos: CP6 tắt pipeline để thử alert ScrapeDown rồi bật lại (mất ~3 phút).
Không in giá trị bí mật. Thoát mã 1 nếu có kiểm tra rớt.
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import io
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from stack import compose_cmd, config_json, read_env  # noqa: E402

ENV = read_env(ROOT / ".env")
HAS_LLM_KEY = bool(read_env(ROOT / ".llm.env").get("LLM_API_KEY"))
LITELLM, AGENT, RESEARCH = "http://127.0.0.1:28108", "http://127.0.0.1:28101", "http://127.0.0.1:28111"
PROM, GRAFANA, LANGFUSE = "http://127.0.0.1:28106", "http://127.0.0.1:28105", "http://127.0.0.1:28109"
MCP = {"mcp-data": "http://127.0.0.1:28112", "mcp-knowledge": "http://127.0.0.1:28113",
       "mcp-actions": "http://127.0.0.1:28114"}
FAILED: list[str] = []


def check(name, ok, detail=""):
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" | {detail}" if detail else ""))
    if not ok:
        FAILED.append(name)
    return ok


def skip(name, why="thiếu key LLM trong .llm.env"):
    print(f"[SKIPPED] {name} | {why}")


def http(method, url, body=None, headers=None, timeout=60, raw=False):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method,
                                     headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            text = response.read().decode("utf-8", "replace")
            return response.status, (text if raw else (json.loads(text) if text.strip() else None)), response.headers
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace"), error.headers
    except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
        return 0, type(error).__name__, {}


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def jwt_token(role, sub=None, ttl=600):
    """JWT HS256 bằng thư viện chuẩn, cùng định dạng agent-api phát (iss vin-day28)."""
    def b64(data):
        return base64.urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode()).rstrip(b"=")
    now = int(time.time())
    # iat lùi 60 s: đồng hồ host (Windows/macOS) có thể nhanh hơn VM Docker; PyJWT từ chối iat ở tương lai
    head = b64({"alg": "HS256", "typ": "JWT"}) + b"." + b64(
        {"iss": "vin-day28", "sub": sub or role, "role": role, "iat": now - 60, "exp": now + ttl})
    sig = base64.urlsafe_b64encode(hmac.new(ENV["JWT_SECRET"].encode(), head, hashlib.sha256).digest()).rstrip(b"=")
    return (head + b"." + sig).decode()


def compose(*args, stdin=None):
    result = subprocess.run(compose_cmd(*args), cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", input=stdin)
    return result.returncode, (result.stdout + result.stderr).strip()


def psql(query):
    code, out = compose("exec", "-T", "postgres", "psql", "-U", "postgres", "-d", "capstone", "-tAX", "-c", query)
    if code:
        raise RuntimeError(out[-300:])
    return out


# ---------- MCP streamable HTTP (JSON-RPC, có thể trả SSE) ----------
def rpc_payload(text):
    if text.lstrip().startswith("{") or text.lstrip().startswith("["):
        return json.loads(text)
    for line in text.splitlines():
        if line.startswith("data:"):
            return json.loads(line[5:].strip())
    raise ValueError("phản hồi MCP không phải JSON/SSE")


def mcp_session(base, token):
    headers = {**bearer(token), "Accept": "application/json, text/event-stream"}
    status, body, resp_headers = http("POST", f"{base}/mcp", {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "verify", "version": "1"}},
    }, headers, raw=True)
    if status != 200:
        return status, None
    session = resp_headers.get("mcp-session-id")
    if session:
        headers["mcp-session-id"] = session
    http("POST", f"{base}/mcp", {"jsonrpc": "2.0", "method": "notifications/initialized"}, headers, raw=True)
    return 200, headers


def mcp_rpc(base, token, method, params, request_id=2):
    status, headers = mcp_session(base, token)
    if status != 200:
        return status, None
    status, body, _ = http("POST", f"{base}/mcp", {"jsonrpc": "2.0", "id": request_id, "method": method,
                                                    "params": params}, headers, raw=True)
    try:
        return status, rpc_payload(body)
    except ValueError:
        return status, body


# ---------- các chặng ----------
def cp1():
    from verify_data import cp1 as data_cp1
    import verify_data
    data_cp1()
    FAILED.extend(verify_data.FAILED)
    verify_data.FAILED.clear()
    from check_compose import problems
    found = problems(config_json())
    check("mọi service có mem_limit, cổng 127.0.0.1 trong 28101-28116, có healthcheck", not found, "; ".join(found[:3]))
    status, _, _ = http("GET", f"{LITELLM}/health/liveliness")
    check("LiteLLM /health/liveliness", status == 200, f"HTTP {status}")
    status, _, _ = http("GET", f"{LITELLM}/v1/models", headers=bearer("sk-khong-hop-le-" + uuid.uuid4().hex))
    check("LiteLLM key sai -> 401", status == 401, f"HTTP {status}")
    status, models, _ = http("GET", f"{LITELLM}/v1/models", headers=bearer(ENV["LITELLM_MASTER_KEY"]))
    names = {m["id"] for m in models.get("data", [])} if status == 200 else set()
    check("alias llm và embed", {"llm", "embed"} <= names, str(sorted(names)))
    key = ENV["PIPELINE_EMBED_API_KEY"]
    status, info0, _ = http("GET", f"{LITELLM}/key/info", headers=bearer(key))
    status, emb, _ = http("POST", f"{LITELLM}/v1/embeddings", {"model": "embed", "input": ["Ai được phê duyệt hạn mức?"]},
                          bearer(key))
    dim = len(emb["data"][0]["embedding"]) if status == 200 else 0
    check("POST /v1/embeddings model embed -> 384 chiều (virtual key pipeline)", dim == 384, f"HTTP {status}, {dim} chiều")
    time.sleep(3)  # spend ghi bất đồng bộ
    status, info1, _ = http("GET", f"{LITELLM}/key/info", headers=bearer(key))
    def spend(data):
        data = data if isinstance(data, dict) else {}
        return data.get("info", data).get("spend")
    check("embedding được ghi spend log cho key", status == 200 and spend(info1) is not None,
          f"spend {spend(info0)} -> {spend(info1)} USD (embed giá 0)")
    status, metrics, _ = http("GET", f"{LITELLM}/metrics/", raw=True)
    check("LiteLLM /metrics/ có chuỗi litellm_*", status == 200 and "litellm_" in metrics, f"HTTP {status}")
    status, _, _ = http("POST", f"{LITELLM}/v1/chat/completions", {"model": "llm", "messages": [
        {"role": "user", "content": "Xin chào"}], "max_tokens": 8}, bearer(key))
    check("key chỉ-embed bị chặn gọi llm", status in (401, 403), f"HTTP {status}")
    if HAS_LLM_KEY:
        status, reply, _ = http("POST", f"{LITELLM}/v1/chat/completions", {"model": "llm", "messages": [
            {"role": "user", "content": "Chào bằng tiếng Việt trong một câu."}], "max_tokens": 64},
            bearer(ENV["AGENT_LITELLM_API_KEY"]), timeout=90)
        text = reply["choices"][0]["message"]["content"] if status == 200 else ""
        check("một lệnh chat qua alias llm trả lời được", bool(text.strip()), f"HTTP {status}")
    else:
        skip("một lệnh chat qua alias llm")


def cp2():
    import verify_data
    verify_data.cp2()
    FAILED.extend(verify_data.FAILED)
    verify_data.FAILED.clear()


def cp3():
    import verify_data
    verify_data.cp3()
    verify_data.docs()
    FAILED.extend(verify_data.FAILED)
    verify_data.FAILED.clear()


def cp4():
    analyst, viewer = jwt_token("analyst"), jwt_token("viewer")
    expected = {"mcp-data": {"describe_dataset", "read_crm", "read_erp", "query_gold", "get_lineage"},
                "mcp-knowledge": {"search_documents", "get_document"}, "mcp-actions": {"create_credit_request"}}
    for name, base in MCP.items():
        status, _, _ = http("POST", f"{base}/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        check(f"{name}: không JWT -> 401", status == 401, f"HTTP {status}")
        status, payload = mcp_rpc(base, analyst, "tools/list", {})
        tools = {t["name"] for t in (payload or {}).get("result", {}).get("tools", [])} if isinstance(payload, dict) else set()
        check(f"{name}: tools/list đủ công cụ", expected[name] <= tools, str(sorted(tools)))
    status, payload = mcp_rpc(MCP["mcp-data"], viewer, "tools/call", {"name": "read_erp", "arguments": {}})
    check("viewer gọi read_erp thẳng MCP -> 403", status == 403, f"HTTP {status}")
    status, login, _ = http("POST", f"{AGENT}/auth/login", {"username": "viewer", "password": ENV["VIEWER_PASSWORD"]})
    token = login["access_token"] if status == 200 else ""
    status, _, _ = http("POST", f"{AGENT}/tools/call", {"tool": "read_erp", "args": {}}, bearer(token))
    check("viewer gọi read_erp qua backend /tools/call -> 403", status == 403, f"HTTP {status}")
    status, _, _ = http("POST", f"{AGENT}/tools/call", {"tool": "khong_co_tool", "args": {}}, bearer(token))
    check("tool lạ qua /tools/call -> 404", status == 404, f"HTTP {status}")
    account = psql("SELECT id FROM crm.accounts WHERE status = 'active' ORDER BY random() LIMIT 1")
    key = "verify-cp4-" + uuid.uuid4().hex
    args = {"account_id": account, "requested_vnd": 10_000_000, "reason": "kiểm tra idempotency CP4", "idempotency_key": key}
    replies = [mcp_rpc(MCP["mcp-actions"], analyst, "tools/call", {"name": "create_credit_request", "arguments": args},
                       request_id=i) for i in (2, 3)]
    rows = psql(f"SELECT count(*) FROM erp.credit_requests WHERE idempotency_key = '{key}'")
    check("create_credit_request 2 lần cùng key -> 1 dòng", rows == "1" and all(s == 200 for s, _ in replies),
          f"{rows} dòng, HTTP {[s for s, _ in replies]}")
    status, card, _ = http("GET", f"{RESEARCH}/.well-known/agent-card.json")
    check("agent card đọc được không cần token", status == 200 and bool(card.get("skills")), f"HTTP {status}")
    task = {"jsonrpc": "2.0", "id": "v1", "method": "message/send", "params": {"message": {
        "kind": "message", "role": "user", "messageId": uuid.uuid4().hex,
        "parts": [{"kind": "text", "text": "Trần hạn mức theo phân khúc là bao nhiêu?"}]}}}
    status, _, _ = http("POST", f"{RESEARCH}/", task)
    check("gửi tác vụ A2A không token -> bị chặn", status in (401, 403), f"HTTP {status}")
    if HAS_LLM_KEY:
        status, body, _ = http("POST", f"{RESEARCH}/", task, bearer(ENV["A2A_TOKEN"]), timeout=120)
        state = (body or {}).get("result", {}).get("status", {}).get("state") if isinstance(body, dict) else None
        check("gửi tác vụ A2A có token -> completed", status == 200 and state == "completed", f"HTTP {status}, {state}")
    else:
        skip("tác vụ A2A có token")


def sandbox_run(code):
    script = ("import json,os,urllib.request;r=urllib.request.Request('http://sandbox-runner:8000/run',"
              "data=json.dumps({'code':" + json.dumps(code) + "}).encode(),headers={'Authorization':'Bearer '+"
              "os.environ['SANDBOX_TOKEN'],'Content-Type':'application/json'});"
              "print(urllib.request.urlopen(r,timeout=30).read().decode())")
    code_, out = compose("exec", "-T", "agent-api", "python", "-c", script)
    return json.loads(out.splitlines()[-1]) if code_ == 0 else {"error": out[-200:]}


def cp5():
    result = sandbox_run("print(sum(range(1, 101)))")
    check("sandbox tính tổng 1..100 = 5050", result.get("exit_code") == 0 and result.get("stdout", "").strip() == "5050",
          f"runtime={result.get('runtime')}")
    result = sandbox_run("import urllib.request\nurllib.request.urlopen('http://example.com', timeout=3)")
    check("sandbox gọi mạng -> lỗi thật", result.get("exit_code") not in (0, None), (result.get("stderr") or "")[-120:])
    login = http("POST", f"{AGENT}/auth/login", {"username": "analyst", "password": ENV["ANALYST_PASSWORD"]})[1]
    status, probe, _ = http("GET", f"{AGENT}/sandbox/probe", headers=bearer(login["access_token"]))
    check("GET /sandbox/probe báo runtime", status == 200 and probe.get("runtime") in ("runsc", "runc"), str(probe))
    if not HAS_LLM_KEY:
        skip("nhớ hội thoại sau restart agent-api và các case chat (chạy make test)")
        return
    print("Các case chat (gồm nhớ sau restart) chạy bằng: python tests/acceptance/run.py --only 6,8")
    result = subprocess.run([sys.executable, "tests/acceptance/run.py", "--only", "6,8"], cwd=ROOT,
                            capture_output=True, text=True, encoding="utf-8")
    print(result.stdout[-1500:])
    check("case 6 (nhớ sau restart) và 8 (sandbox) qua /chat", result.returncode == 0)


def cp6(chaos=False):
    status, targets, _ = http("GET", f"{PROM}/api/v1/targets?state=active")
    active = targets["data"]["activeTargets"] if status == 200 else []
    down = [t["labels"]["job"] for t in active if t["health"] != "up"]
    check("Prometheus 10/10 target up", len(active) == 10 and not down, f"{len(active) - len(down)}/{len(active)} up, down={down}")
    status, rules, _ = http("GET", f"{PROM}/api/v1/rules")
    groups = rules["data"]["groups"] if status == 200 else []
    alerts = [r for g in groups for r in g["rules"] if r["type"] == "alerting"]
    recording = [r for g in groups for r in g["rules"] if r["type"] == "recording"]
    check("SLO rule nạp (alert + recording)", len(alerts) >= 5 and len(recording) >= 2, f"{len(alerts)} alert, {len(recording)} recording")
    firing = [r["name"] for r in alerts if r["state"] == "firing"]
    check("không alert nào bắn khi hệ thống bình thường", not firing, str(firing))
    auth = {"Authorization": "Basic " + base64.b64encode(f"admin:{ENV['GRAFANA_ADMIN_PASSWORD']}".encode()).decode()}
    status, found, _ = http("GET", f"{GRAFANA}/api/search?type=dash-db", headers=auth)
    panels = 0
    for dash in (found if status == 200 else []):
        s, body, _ = http("GET", f"{GRAFANA}/api/dashboards/uid/{dash['uid']}", headers=auth)
        if s == 200:
            panels = max(panels, len([p for p in body["dashboard"].get("panels", []) if p.get("type") != "row"]))
    check("Grafana dashboard >= 12 panel", panels >= 12, f"{panels} panel")
    status, _, _ = http("GET", f"{LANGFUSE}/api/public/health")
    check("Langfuse /api/public/health", status == 200, f"HTTP {status}")
    lf = {"Authorization": "Basic " + base64.b64encode(
        f"{ENV['LANGFUSE_PUBLIC_KEY']}:{ENV['LANGFUSE_SECRET_KEY']}".encode()).decode()}
    status, traces, _ = http("GET", f"{LANGFUSE}/api/public/traces?limit=50", headers=lf)
    check("khóa dự án Langfuse khởi tạo sẵn dùng được", status == 200, f"HTTP {status}")
    names = {t.get("name") for t in (traces or {}).get("data", [])} if status == 200 else set()
    if HAS_LLM_KEY:
        check("Langfuse có trace agent-chat và trace LiteLLM", "agent-chat" in names and len(names) >= 2, str(sorted(n for n in names if n)))
    else:
        skip("trace agent-chat/LiteLLM trong Langfuse")
    if not chaos:
        print("[INFO] thử alert ScrapeDown: python scripts/verify.py cp6 --chaos")
        return
    compose("stop", "pipeline")
    try:
        deadline, state = time.monotonic() + 180, None
        while time.monotonic() < deadline:
            rules = http("GET", f"{PROM}/api/v1/rules")[1]
            state = {r["name"]: r["state"] for g in rules["data"]["groups"] for r in g["rules"] if r["type"] == "alerting"}
            if state.get("ScrapeDown") == "firing":
                break
            time.sleep(10)
        check("tắt pipeline -> ScrapeDown firing", state.get("ScrapeDown") == "firing", str(state))
    finally:
        compose("start", "pipeline")
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        rules = http("GET", f"{PROM}/api/v1/rules")[1]
        state = {r["name"]: r["state"] for g in rules["data"]["groups"] for r in g["rules"] if r["type"] == "alerting"}
        if state.get("ScrapeDown") == "inactive":
            break
        time.sleep(10)
    check("bật lại pipeline -> ScrapeDown hết", state.get("ScrapeDown") == "inactive", str(state))


def cp7():
    tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8").stdout.split()
    check("không có .env/.llm.env trong git", not [f for f in tracked if f.endswith((".env", ".llm.env"))
                                                     and not f.endswith(".example")])
    secrets = {k: v for k, v in {**ENV, **read_env(ROOT / ".llm.env")}.items()
               if any(m in k for m in ("KEY", "PASSWORD", "SECRET", "TOKEN")) and len(v) >= 16}
    leaked_files = []
    for path in tracked:
        try:
            text = (ROOT / path).read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if any(v in text for v in secrets.values()):
            leaked_files.append(path)
    check("không file nào trong git chứa giá trị bí mật của .env", not leaked_files, str(leaked_files[:5]))
    code, logs = compose("logs", "--no-color", "--tail", "5000")
    leaked = sorted(k for k, v in secrets.items() if v in logs)
    check("log mọi container không chứa giá trị bí mật", code == 0 and not leaked, f"tên biến lộ: {leaked}")
    runs = sorted((ROOT / "evidence").glob("make-test-*.json"))
    summary = [f"{p.stem}: {json.loads(p.read_text(encoding='utf-8'))['passed']}/10" for p in runs[-3:]]
    print(f"[INFO] lần make test gần nhất: {summary or 'chưa có'}")
    if not HAS_LLM_KEY:
        skip("make test 3 lần liên tiếp")


STEPS = {"cp1": ("core", cp1), "cp2": ("cdc", cp2), "cp3": ("lakehouse", cp3), "cp4": ("gateway-mcp-a2a", cp4),
         "cp5": ("agent", cp5), "cp6": ("observability", cp6), "cp7": ("integration", cp7)}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    chaos = "--chaos" in sys.argv
    wanted = [a for a in sys.argv[1:] if a in STEPS] or list(STEPS)
    total_failed = []
    for name in wanted:
        label, func = STEPS[name]
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        buffer = io.StringIO()
        FAILED.clear()
        with contextlib.redirect_stdout(buffer):
            print(f"# {name} · {label} — {datetime.now(timezone.utc).isoformat(timespec='seconds')} "
                  f"(key LLM: {'có' if HAS_LLM_KEY else 'không'})")
            try:
                func(chaos) if name == "cp6" else func()
            except Exception as error:  # lỗi hạ tầng: ghi lại loại lỗi, không in bí mật
                check(f"{name} chạy hết", False, f"{type(error).__name__}: {str(error)[:200]}")
            print(f"KẾT QUẢ {name}: {'ĐẠT' if not FAILED else 'RỚT: ' + '; '.join(FAILED)}")
        text = buffer.getvalue()
        sys.stdout.write(text)
        (ROOT / "evidence" / f"{name}-{label}-{stamp}.txt").write_text(text, encoding="utf-8")
        total_failed += [f"{name}: {f}" for f in FAILED]
    return 1 if total_failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
