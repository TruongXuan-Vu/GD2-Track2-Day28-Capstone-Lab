"""Sinh bí mật ngẫu nhiên vào .env cho các service phần Dữ liệu (vùng 5).

Dùng: python scripts/init_env.py [--env .env]
- Chỉ điền biến đang trống hoặc chưa có; giá trị đã có được giữ nguyên (chạy lại an toàn).
- Không bao giờ in giá trị ra màn hình.
- Biến của vùng khác (LiteLLM master key, JWT, sandbox, A2A, user, key LLM) để vùng đó tự sinh.
"""
import argparse
import os
import re
import secrets
import sys

DATA_SECRETS = [
    # Postgres: superuser + role của vùng 5
    "PG_ADMIN_PASSWORD", "CDC_PASSWORD", "INGEST_DB_PASSWORD", "AIRFLOW_DB_PASSWORD",
    # Postgres init tạo sẵn role cho vùng khác (init chỉ chạy một lần khi volume rỗng)
    "APP_DB_PASSWORD", "AGENT_DB_PASSWORD", "LITELLM_DB_PASSWORD", "LANGFUSE_DB_PASSWORD",
    # MinIO, Qdrant, API pipeline, Airflow (tài khoản web + khóa phiên)
    "MINIO_ROOT_PASSWORD", "QDRANT_API_KEY", "PIPELINE_TOKEN", "AIRFLOW_ADMIN_PASSWORD", "AIRFLOW_SECRET_KEY",
]
LINE = re.compile(r"^([A-Z0-9_]+)=(.*)$")


def fill(text, names=DATA_SECRETS):
    """Trả (văn bản mới, danh sách biến vừa sinh)."""
    out, seen, made = [], set(), []
    for line in text.splitlines():
        m = LINE.match(line)
        if m and m.group(1) in names:
            seen.add(m.group(1))
            if not m.group(2).strip():
                line = f"{m.group(1)}={secrets.token_hex(16)}"
                made.append(m.group(1))
        out.append(line)
    for name in names:
        if name not in seen:
            out.append(f"{name}={secrets.token_hex(16)}")
            made.append(name)
    return "\n".join(out) + "\n", made


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--env", default=".env")
    args = ap.parse_args()
    if os.path.exists(args.env):
        with open(args.env, encoding="utf-8") as f:
            text = f.read()
    elif os.path.exists(".env.example"):
        with open(".env.example", encoding="utf-8") as f:
            text = f.read()
    else:
        text = ""
    new, made = fill(text)
    tmp = args.env + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(new)
    os.chmod(tmp, 0o600)  # Windows chỉ tôn trọng một phần; trên Linux/macOS là 600 thật
    os.replace(tmp, args.env)
    sys.stdout.reconfigure(encoding="utf-8")  # console Windows mặc định cp1252, không in được tiếng Việt
    print(f"{args.env}: sinh mới {len(made)} biến: {', '.join(made) or '(không có)'}")


if __name__ == "__main__":
    main()
