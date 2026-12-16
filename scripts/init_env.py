"""Sinh bí mật ngẫu nhiên vào .env cho mọi service của nhóm (không gồm key nhà cung cấp LLM).

Dùng: python scripts/init_env.py [--env .env]
- Chỉ điền biến đang trống hoặc chưa có; giá trị đã có được giữ nguyên (chạy lại an toàn).
- Không bao giờ in giá trị ra màn hình.
- Không sinh key nhà cung cấp LLM (.llm.env, nhóm tự điền).
- Virtual key LiteLLM được sinh giá trị ở đây; `scripts/models.py keys` (gọi trong make up) đăng ký
  đúng giá trị đó vào LiteLLM kèm model, ngân sách, quyền MCP.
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
TEAM_SECRETS = [
    # Gateway, agent, MCP (vùng 1-4)
    "LITELLM_MASTER_KEY", "LITELLM_SALT_KEY", "JWT_SECRET", "APPROVAL_SECRET", "METRICS_TOKEN",
    "SANDBOX_TOKEN", "A2A_TOKEN", "ANALYST_PASSWORD", "VIEWER_PASSWORD",
    "AGENT_LITELLM_API_KEY", "RESEARCH_LITELLM_API_KEY", "PIPELINE_EMBED_API_KEY", "KNOWLEDGE_EMBED_API_KEY",
    # Quan sát (vùng 6)
    "GRAFANA_ADMIN_PASSWORD", "REDIS_PASSWORD", "CLICKHOUSE_PASSWORD",
    "LANGFUSE_SALT", "LANGFUSE_ENCRYPTION_KEY", "LANGFUSE_NEXTAUTH_SECRET",
    # Khóa dự án Langfuse sinh trước, langfuse-web tạo dự án bằng LANGFUSE_INIT_* -> không cần thao tác UI
    "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "LANGFUSE_ADMIN_PASSWORD",
]
SECRETS = DATA_SECRETS + TEAM_SECRETS
VIRTUAL_KEYS = ("AGENT_LITELLM_API_KEY", "RESEARCH_LITELLM_API_KEY", "PIPELINE_EMBED_API_KEY", "KNOWLEDGE_EMBED_API_KEY")
FORMATS = {  # định dạng bắt buộc của từng phần mềm; còn lại 32 ký tự hex
    **{name: (lambda: "sk-" + secrets.token_hex(24)) for name in VIRTUAL_KEYS},  # LiteLLM đòi tiền tố sk-
    "LITELLM_MASTER_KEY": lambda: "sk-" + secrets.token_hex(24),
    "LITELLM_SALT_KEY": lambda: "sk-" + secrets.token_hex(24),
    "LANGFUSE_ENCRYPTION_KEY": lambda: secrets.token_hex(32),  # Langfuse đòi đúng 64 ký tự hex
    "LANGFUSE_PUBLIC_KEY": lambda: "pk-lf-" + secrets.token_hex(16),
    "LANGFUSE_SECRET_KEY": lambda: "sk-lf-" + secrets.token_hex(16),
}
LINE = re.compile(r"^([A-Z0-9_]+)=(.*)$")


def new_secret(name):
    return FORMATS.get(name, lambda: secrets.token_hex(16))()


def fill(text, names=SECRETS):
    """Trả (văn bản mới, danh sách biến vừa sinh)."""
    out, seen, made = [], set(), []
    for line in text.splitlines():
        m = LINE.match(line)
        if m and m.group(1) in names:
            seen.add(m.group(1))
            if not m.group(2).strip():
                line = f"{m.group(1)}={new_secret(m.group(1))}"
                made.append(m.group(1))
        out.append(line)
    for name in names:
        if name not in seen:
            out.append(f"{name}={new_secret(name)}")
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
