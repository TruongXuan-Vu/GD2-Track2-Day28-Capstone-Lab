"""Lệnh tự kiểm chạy trong container pipeline.

    python -m app.cli "Ai được phê duyệt hạn mức tín dụng?" viewer   # tìm tài liệu có lọc vai trò
    python -m app.cli sql "SELECT count(*) FROM accounts"            # SQL trên Silver (accounts, orders, credit_requests)
    python -m app.cli reset-bronze                                   # khôi phục sau OffsetReset (docs/DATA-DEFINITIONS.md)

Bộ test chấp nhận dùng lệnh sql để lấy "sự thật" độc lập với query_gold. DuckDB chạy trong bộ nhớ trên
bản sao Arrow của Silver nên không ghi được gì vào lakehouse.
"""
import json
import sys

import duckdb

from . import data_steps, docs_steps
from .main import embed_fn, lake, qdrant


def silver_sql(query):
    con = duckdb.connect()
    for name, table in data_steps.read_silver(lake()).items():
        con.register(name, table)
    cur = con.execute(query)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1] == "reset-bronze":
        data_steps.reset_bronze(lake())
        print("đã xóa bronze/cdc và quarantine/bronze_cdc; lượt DAG sau nạp lại từ offset 0")
    elif sys.argv[1] == "sql":
        print(json.dumps(silver_sql(sys.argv[2]), ensure_ascii=False, default=str))
    else:
        query, role = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "viewer"
        print(json.dumps(docs_steps.search(qdrant(), embed_fn, query, role), ensure_ascii=False, indent=1))
