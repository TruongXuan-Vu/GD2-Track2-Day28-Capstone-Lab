"""Data contract dạng ODCS v3: schema[].quality[] kiểu sql, query trả về các dòng vi phạm, mustBe = 0."""
import duckdb
import yaml

from .lake import now_iso, stamp


class ContractViolation(Exception):
    def __init__(self, failed, report):
        super().__init__(f"vi phạm hợp đồng: {', '.join(failed)}")
        self.failed = failed
        self.report = report


def load(path):
    with open(path, encoding="utf-8") as f:
        spec = yaml.safe_load(f)
    assert spec.get("kind") == "DataContract" and str(spec.get("apiVersion", "")).startswith("v3"), "không phải ODCS v3"
    checks = []
    for obj in spec["schema"]:
        cols = ", ".join(repr(p["name"]) for p in obj["properties"])
        # cột khai báo trong schema phải có thật trong bảng (bắt lệch schema)
        checks.append({"name": f"{obj['name']}_schema_columns", "sql":
                       f"SELECT c FROM unnest([{cols}]) t(c) WHERE c NOT IN "
                       f"(SELECT column_name FROM (DESCRIBE {obj['name']}))"})
        for q in obj.get("quality", []):
            assert q["type"] == "sql" and q.get("mustBe", 0) == 0, f"chỉ hỗ trợ quality sql mustBe 0: {q['name']}"
            checks.append({"name": q["name"], "sql": q["query"]})
    names = [c["name"] for c in checks]
    assert len(names) == len(set(names)), "tên check trùng"
    return {"dataset": spec["name"], "checks": checks}


def run(lake, spec, tables, run_id):
    """tables: {tên view: pyarrow.Table}. Ghi báo cáo vào contracts/, quarantine nếu vi phạm."""
    con = duckdb.connect()
    for name, table in tables.items():
        con.register(name, table)
    results, quarantine = [], []
    for check in spec["checks"]:
        n = con.execute(f"SELECT count(*) FROM ({check['sql']})").fetchone()[0]
        results.append({"name": check["name"], "violations": n})
        if n:
            cur = con.execute(f"SELECT * FROM ({check['sql']}) LIMIT 20")
            cols = [d[0] for d in cur.description]
            quarantine.append({"check": check["name"], "violations": n,
                               "sample": [dict(zip(cols, r)) for r in cur.fetchall()]})
    failed = [r["name"] for r in results if r["violations"]]
    day, ts = stamp()
    report = {"dataset": spec["dataset"], "run_id": run_id, "checked_at": now_iso(),
              "checks": results, "failed": failed, "ok": not failed}
    lake.put_json(f"contracts/{spec['dataset']}/{day}/{ts}.json", report)
    if failed:
        lake.put_json(f"quarantine/{spec['dataset']}/{day}/{ts}.json",
                      {"run_id": run_id, "at": report["checked_at"], "violations": quarantine})
        raise ContractViolation(failed, report)
    return report
