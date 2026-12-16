"""Nạp seed vào Postgres CHỈ KHI crm.accounts còn rỗng (chạy lại an toàn, không làm lệch Bronze).

Chạy như job một lần `seed-data` trong compose:  DATA_SEED=<số> (mặc định 28).
"""
import os
import sys

import psycopg

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from generate_seed import generate, to_sql  # noqa: E402

if __name__ == "__main__":
    seed = int(os.environ.get("DATA_SEED") or 28)
    with psycopg.connect(os.environ["PG_DSN"]) as conn:
        n = conn.execute("SELECT count(*) FROM crm.accounts").fetchone()[0]
        if n:
            print(f"bỏ qua: crm.accounts đã có {n} dòng (đổi seed = docker compose down -v rồi dựng lại)")
            sys.exit(0)
    with psycopg.connect(os.environ["PG_DSN"], autocommit=True) as conn:  # file seed tự có BEGIN/COMMIT
        conn.execute(to_sql(generate(seed)))
    print(f"đã nạp seed={seed}")
