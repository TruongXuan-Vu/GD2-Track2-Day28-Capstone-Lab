"""Pipeline dữ liệu: bronze -> silver -> contract -> gold -> publish.

Mọi bước idempotent; trạng thái chỉ nằm trong lake (Delta + manifest), không nằm trong bộ nhớ process.
"""
import hashlib
import json
import re
import time

import duckdb
import pyarrow as pa
import pyarrow.fs as pafs

from . import contract
from .lake import now_iso

TOPICS = {  # topic -> (bảng silver, tiền tố id)
    "vin.crm.accounts": ("accounts", "C"),
    "vin.erp.orders": ("orders", "O"),
    "vin.erp.credit_requests": ("credit_requests", "R"),
}
BRONZE = "bronze/cdc"
BRONZE_QUARANTINE = "quarantine/bronze_cdc"
MANIFEST = "manifests/latest.json"
OPS = {"r", "c", "u", "d"}
TOMBSTONE = "t"  # value null sau một delete

BRONZE_SCHEMA = pa.schema([("topic", pa.string()), ("offset_id", pa.int64()), ("key_id", pa.string()),
                           ("op", pa.string()), ("after_json", pa.string()), ("source_ms", pa.int64())])
QUARANTINE_SCHEMA = pa.schema([("topic", pa.string()), ("offset_id", pa.int64()), ("reason", pa.string()),
                               ("raw", pa.string()), ("run_id", pa.string())])
SILVER_SCHEMAS = {
    "accounts": pa.schema([("id", pa.string()), ("display_name", pa.string()), ("region", pa.string()),
                           ("segment", pa.string()), ("status", pa.string()), ("credit_vnd", pa.int64()),
                           ("updated_at", pa.string())]),
    "orders": pa.schema([("id", pa.string()), ("account_id", pa.string()), ("amount_vnd", pa.int64()),
                         ("status", pa.string()), ("updated_at", pa.string())]),
    "credit_requests": pa.schema([("id", pa.string()), ("account_id", pa.string()), ("requested_vnd", pa.int64()),
                                  ("reason", pa.string()), ("status", pa.string()), ("idempotency_key", pa.string()),
                                  ("updated_at", pa.string())]),
}


class OffsetReset(Exception):
    """Kafka có ít sự kiện hơn bronze đã lưu: thường do xóa volume Kafka mà giữ MinIO."""


# ---------------------------------------------------------------- bronze
def parse_message(topic, offset, key, value):
    """Trả (dòng bronze, None) hoặc (None, lý do quarantine)."""
    prefix = TOPICS[topic][1]
    try:
        key_id = json.loads(key)["id"] if key is not None else None
    except (ValueError, TypeError, KeyError):
        return None, "khóa không phải JSON có trường id"
    if not isinstance(key_id, str) or not re.fullmatch(rf"{prefix}-\d+", key_id):
        return None, f"id sai dạng {prefix}-<số>"
    if value is None:
        return {"topic": topic, "offset_id": offset, "key_id": key_id, "op": TOMBSTONE,
                "after_json": None, "source_ms": None}, None
    try:
        ev = json.loads(value)
    except ValueError:
        return None, "value không phải JSON"
    op = ev.get("op")
    if op not in OPS:
        return None, f"op không hợp lệ: {op!r}"
    after = ev.get("after")
    if op != "d" and (not isinstance(after, dict) or after.get("id") != key_id):
        return None, "after thiếu hoặc id không khớp khóa"
    source_ms = (ev.get("source") or {}).get("ts_ms") or ev.get("ts_ms")
    return {"topic": topic, "offset_id": offset, "key_id": key_id, "op": op,
            "after_json": json.dumps(after, ensure_ascii=False) if op != "d" else None,
            "source_ms": source_ms}, None


def _max_offsets(*tables):
    out = {}
    for t in tables:
        if t is None or t.num_rows == 0:
            continue
        for row in t.group_by("topic").aggregate([("offset_id", "max")]).to_pylist():
            out[row["topic"]] = max(out.get(row["topic"], -1), row["offset_id_max"])
    return out


def _behind(lake, bronze_max):
    """Bronze đã có sự kiện mà chưa được công bố -> phải chạy tiếp dù không có sự kiện mới."""
    published = (lake.get_json(MANIFEST) or {}).get("bronze_offsets", {})
    return any(off > published.get(topic, -1) for topic, off in bronze_max.items())


def bronze(lake, source, run_id):
    bronze_t = lake.read(BRONZE)
    done = _max_offsets(bronze_t, lake.read(BRONZE_QUARANTINE))
    # Chụp high watermark của mọi topic TRƯỚC khi đọc: một lượt luôn chứa đủ một transaction nguồn
    # (xóa khách cascade sang đơn hàng nằm ở hai topic khác nhau).
    marks = {t: source.high_watermark(t) for t in TOPICS}
    rows, bad = [], []
    for topic, high in marks.items():
        if high is None:  # topic chưa tồn tại (bảng nguồn chưa có sự kiện nào)
            continue
        start = done.get(topic, -1) + 1
        if high < start:
            raise OffsetReset(f"{topic}: Kafka high watermark {high} < offset đã xử lý {start - 1}")
        for offset, key, value in source.fetch(topic, start, high):
            row, reason = parse_message(topic, offset, key, value)
            if row:
                rows.append(row)
            else:
                raw = value.decode("utf-8", "replace")[:2000] if isinstance(value, bytes) else str(value)[:2000]
                bad.append({"topic": topic, "offset_id": offset, "reason": reason, "raw": raw, "run_id": run_id})
    if rows:
        lake.write(BRONZE, pa.Table.from_pylist(rows, BRONZE_SCHEMA), "append")
    if bad:
        lake.write(BRONZE_QUARANTINE, pa.Table.from_pylist(bad, QUARANTINE_SCHEMA), "append")
    bronze_max = _max_offsets(lake.read(BRONZE)) if rows else _max_offsets(bronze_t)
    behind = _behind(lake, bronze_max)
    return {"changed": bool(rows) or behind, "new_events": len(rows), "quarantined": len(bad),
            "behind_publication": behind, "watermarks": marks, "rows": len(rows)}


def reset_bronze(lake):
    """Khôi phục sau OffsetReset (topic Kafka bị tạo lại, Debezium snapshot lại từ offset 0):
    xóa bronze/cdc và quarantine của nó để lượt sau nạp lại từ đầu. Silver/Gold dựng lại từ snapshot,
    Gold so content hash nên dữ liệu không đổi thì không có version mới."""
    for name in (BRONZE, BRONZE_QUARANTINE):
        path = f"{lake.json_root}/{name}"
        if lake.fs.get_file_info(path).type != pafs.FileType.NotFound:
            lake.fs.delete_dir(path)


# ---------------------------------------------------------------- silver
def silver(lake, run_id):
    bronze_t = lake.read(BRONZE)
    if bronze_t is None:
        raise RuntimeError("bronze/cdc chưa có dữ liệu")
    con = duckdb.connect()
    con.register("bronze", bronze_t)
    counts = {}
    for topic, (table, _) in TOPICS.items():
        latest = con.execute("""
            SELECT after_json FROM (
                SELECT op, after_json,
                       row_number() OVER (PARTITION BY key_id ORDER BY offset_id DESC) AS rn
                FROM bronze WHERE topic = ? AND op <> ?)
            WHERE rn = 1 AND op <> 'd'""", [topic, TOMBSTONE]).fetchall()
        schema = SILVER_SCHEMAS[table]
        records = [json.loads(r[0]) for r in latest]
        data = pa.Table.from_pylist([{f.name: rec.get(f.name) for f in schema} for rec in records], schema)
        lake.write(f"silver/{table}", data.sort_by("id"), "overwrite")
        counts[table] = data.num_rows
    return {"ok": True, "rows": counts}


def read_silver(lake):
    return {t: lake.read(f"silver/{t}") for t in SILVER_SCHEMAS}


# ---------------------------------------------------------------- contract
def check_contract(lake, spec, run_id):
    tables = read_silver(lake)
    if any(t is None for t in tables.values()):
        raise RuntimeError("silver chưa đủ bảng")
    report = contract.run(lake, spec, tables, run_id)
    return {"ok": True, "checks": len(report["checks"])}


# ---------------------------------------------------------------- gold
GOLD_FACTS_SQL = """
SELECT a.id AS account_id, a.display_name, a.region, a.segment, a.status, a.credit_vnd,
       CAST(COALESCE(o.n, 0) AS INTEGER) AS confirmed_orders,
       CAST(COALESCE(o.total, 0) AS BIGINT) AS confirmed_total_vnd,
       CAST(COALESCE(r.n, 0) AS INTEGER) AS open_requests
FROM accounts a
LEFT JOIN (SELECT account_id, count(*) AS n, sum(amount_vnd) AS total
           FROM orders WHERE status IN ('confirmed', 'paid') GROUP BY account_id) o ON o.account_id = a.id
LEFT JOIN (SELECT account_id, count(*) AS n
           FROM credit_requests WHERE status = 'submitted' GROUP BY account_id) r ON r.account_id = a.id
ORDER BY a.id
"""
GOLD_REGION_SQL = """
SELECT region, CAST(count(*) AS INTEGER) AS accounts, CAST(sum(credit_vnd) AS BIGINT) AS total_credit_vnd,
       CAST(sum(confirmed_orders) AS INTEGER) AS confirmed_orders,
       CAST(sum(confirmed_total_vnd) AS BIGINT) AS confirmed_total_vnd,
       CAST(sum(open_requests) AS INTEGER) AS open_requests
FROM facts GROUP BY region ORDER BY region
"""


def content_hash(table, key):
    if table is None:
        return None
    rows = sorted(table.to_pylist(), key=lambda r: r[key])
    return hashlib.sha256(json.dumps(rows, sort_keys=True, default=str).encode()).hexdigest()


def gold(lake, run_id):
    con = duckdb.connect()
    for name, t in read_silver(lake).items():
        con.register(name, t)
    facts = con.execute(GOLD_FACTS_SQL).arrow()
    con.register("facts", facts)
    region = con.execute(GOLD_REGION_SQL).arrow()
    changed = False
    # Chỉ tạo version mới khi nội dung đổi: replay / clear task trên Airflow không được tăng gold_version
    for name, table, key in (("gold/account_facts", facts, "account_id"), ("gold/region_summary", region, "region")):
        if content_hash(lake.read(name), key) != content_hash(table, key):
            lake.write(name, table, "overwrite")
            changed = True
    return {"changed": changed, "gold_version": lake.version("gold/account_facts"),
            "rows": {"gold/account_facts": facts.num_rows, "gold/region_summary": region.num_rows}}


# ---------------------------------------------------------------- publish
SERVING_COLS = ["account_id", "display_name", "region", "segment", "status", "credit_vnd",
                "confirmed_orders", "confirmed_total_vnd", "open_requests"]


def publish(lake, pg_connect, run_id):
    version = lake.version("gold/account_facts")
    if version is None:
        raise RuntimeError("chưa có Gold để công bố")
    facts = lake.read("gold/account_facts", version).to_pylist()
    published_at = now_iso()
    cols = SERVING_COLS + ["gold_version", "published_at"]
    upsert = (f"INSERT INTO serving.account_features ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) "
              f"ON CONFLICT (account_id) DO UPDATE SET "
              + ", ".join(f"{c} = EXCLUDED.{c}" for c in cols[1:]))
    with pg_connect() as conn:  # một transaction: upsert + xóa khách không còn trong Gold
        with conn.cursor() as cur:
            cur.executemany(upsert, [[r[c] for c in SERVING_COLS] + [version, published_at] for r in facts])
            cur.execute("DELETE FROM serving.account_features WHERE NOT (account_id = ANY(%s))",
                        ([r["account_id"] for r in facts],))
            removed = cur.rowcount
    bronze_t = lake.read(BRONZE)
    source_ms = [m for m in bronze_t.column("source_ms").to_pylist() if m] if bronze_t is not None else []
    manifest = {
        "gold_version": version, "region_summary_version": lake.version("gold/region_summary"),
        "published_at": published_at, "published_ms": int(time.time() * 1000),
        "cdc_delay_seconds": round(time.time() - max(source_ms) / 1000, 3) if source_ms else None,
        "bronze_offsets": _max_offsets(bronze_t), "accounts": len(facts), "run_id": run_id,
    }
    lake.put_json(MANIFEST, manifest)
    return {"ok": True, **manifest, "serving_removed": removed, "rows": {"serving.account_features": len(facts)}}
