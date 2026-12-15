"""Bộ sinh dữ liệu mẫu CRM/ERP có tính xác định: cùng seed -> cùng bytes.

Dùng:  python data/generate_seed.py --seed 28 --out data/generated/seed.sql
Nạp (chạy được cả PowerShell, không dùng '<' và không pipe để khỏi hỏng mã hóa tiếng Việt):
    docker compose cp data/generated/seed.sql postgres:/tmp/seed.sql
    docker compose exec postgres psql -U postgres -d capstone -v ON_ERROR_STOP=1 -q -f /tmp/seed.sql
Nạp TRƯỚC khi đăng ký Debezium: file bắt đầu bằng TRUNCATE, nạp lại khi CDC đang chạy sẽ lệch Bronze.
"""
import argparse
import hashlib
import random
from datetime import datetime, timedelta, timezone

# Trần hạn mức theo phân khúc (DATA-SPEC); contract và tài liệu chính sách phải dùng cùng số.
SEGMENT_CAP_VND = {"sme": 400_000_000, "mid": 2_000_000_000, "enterprise": 10_000_000_000}
CREDIT_RANGE_VND = {"sme": (50_000_000, 400_000_000), "mid": (300_000_000, 2_000_000_000),
                    "enterprise": (1_000_000_000, 10_000_000_000)}
ORDER_RANGE_VND = {"sme": (5_000_000, 150_000_000), "mid": (20_000_000, 800_000_000),
                   "enterprise": (100_000_000, 3_000_000_000)}
MAX_REQUEST_VND = 5_000_000_000  # giới hạn của create_credit_request (API-SPEC)

REGIONS = ["Đông Bắc Bộ", "Tây Bắc Bộ", "Đồng bằng sông Hồng", "Bắc Trung Bộ",
           "Duyên hải Nam Trung Bộ", "Tây Nguyên", "Đông Nam Bộ", "Đồng bằng sông Cửu Long"]
LEGAL = ["Công ty TNHH", "Công ty Cổ phần", "Công ty TNHH MTV", "Doanh nghiệp tư nhân"]
NAME_A = ["Minh", "An", "Phát", "Thịnh", "Hưng", "Tân", "Việt", "Hoàng", "Phúc", "Thành",
          "Long", "Đại", "Nam", "Bảo", "Gia", "Kim", "Sao", "Trường", "Quang", "Đức"]
NAME_B = ["Phát", "Long", "Thành", "Hưng", "Tiến", "Khang", "Lộc", "Nguyên", "Anh", "Vượng",
          "Sơn", "Hà", "Phong", "Thái", "Hải", "Mỹ", "Tâm", "Duy", "Tín", "Nghĩa"]
TRADE = ["Thiết bị Văn phòng", "Thương mại Dịch vụ", "Giải pháp Văn phòng", "Đầu tư Thương mại",
         "Công nghệ", "Vật tư Văn phòng", "Sản xuất và Thương mại", "Phân phối"]
REASONS = ["Mở rộng chuỗi cửa hàng", "Đơn hàng mùa cao điểm cuối năm", "Trúng thầu dự án văn phòng",
           "Tăng tồn kho máy in và mực", "Mở chi nhánh mới", "Thanh toán đúng hạn 12 tháng liên tiếp",
           "Hợp đồng cung cấp cho trường học", "Bổ sung vốn lưu động quý tới"]

BASE_TIME = datetime(2026, 1, 1, tzinfo=timezone.utc)  # cố định, không dùng now() để giữ tính xác định


def _money(rng, lo, hi, step=1_000_000):
    return rng.randrange(lo // step, hi // step + 1) * step


def _ts(rng):
    return BASE_TIME + timedelta(seconds=rng.randrange(0, 300 * 86400))


def generate(seed, n_accounts=200, n_orders=2000, n_requests=300):
    rng = random.Random(seed)
    accounts, names = [], set()
    for i in range(n_accounts):
        while True:  # tên duy nhất; vòng lặp xác định vì cùng rng
            name = f"{rng.choice(LEGAL)} {rng.choice(TRADE)} {rng.choice(NAME_A)} {rng.choice(NAME_B)}"
            if name not in names:
                names.add(name)
                break
        segment = rng.choices(["sme", "mid", "enterprise"], weights=[6, 3, 1])[0]
        accounts.append({
            "id": f"C-{1001 + i}", "display_name": name, "region": rng.choice(REGIONS),
            "segment": segment, "status": rng.choices(["active", "paused", "pending"], weights=[8, 1, 1])[0],
            "credit_vnd": _money(rng, *CREDIT_RANGE_VND[segment], step=10_000_000), "updated_at": _ts(rng),
        })
    orders = []
    for i in range(n_orders):
        acc = rng.choice(accounts)
        orders.append({
            "id": f"O-{100001 + i}", "account_id": acc["id"],
            "amount_vnd": _money(rng, *ORDER_RANGE_VND[acc["segment"]]),
            "status": rng.choices(["draft", "confirmed", "paid"], weights=[2, 3, 5])[0], "updated_at": _ts(rng),
        })
    requests = []
    for i in range(n_requests):
        acc = rng.choice(accounts)
        lo = max(10_000_000, acc["credit_vnd"] // 10)
        hi = min(MAX_REQUEST_VND, max(lo, acc["credit_vnd"] // 2))
        requests.append({
            "id": f"R-{500001 + i}", "account_id": acc["id"], "requested_vnd": _money(rng, lo, hi),
            "reason": rng.choice(REASONS),
            "status": rng.choices(["submitted", "approved", "rejected"], weights=[3, 5, 2])[0],
            "idempotency_key": f"seed-{seed}-{i:04d}", "updated_at": _ts(rng),
        })
    return {"accounts": accounts, "orders": orders, "credit_requests": requests}


def _lit(v):
    if isinstance(v, int):
        return str(v)
    if isinstance(v, datetime):
        return f"'{v.isoformat()}'"
    return "'" + str(v).replace("'", "''") + "'"


def to_sql(data):
    tables = [("crm.accounts", data["accounts"]), ("erp.orders", data["orders"]),
              ("erp.credit_requests", data["credit_requests"])]
    out = ["BEGIN;", "TRUNCATE erp.credit_requests, erp.orders, crm.accounts;"]
    for table, rows in tables:
        cols = list(rows[0])
        out.append(f"INSERT INTO {table} ({', '.join(cols)}) VALUES")
        out.append(",\n".join("(" + ", ".join(_lit(r[c]) for c in cols) + ")" for r in rows) + ";")
    out.append("COMMIT;")
    return "\n".join(out) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seed", type=int, default=28)
    ap.add_argument("--out", default="data/generated/seed.sql")
    args = ap.parse_args()
    sql = to_sql(generate(args.seed)).encode("utf-8")
    import os
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "wb") as f:  # nhị phân: không để Windows đổi \n thành \r\n
        f.write(sql)
    print(f"{args.out} seed={args.seed} sha256={hashlib.sha256(sql).hexdigest()}")


if __name__ == "__main__":
    main()
