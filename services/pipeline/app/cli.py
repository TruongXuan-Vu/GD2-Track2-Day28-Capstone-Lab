"""Tìm tài liệu có lọc vai trò, dùng cho tự kiểm từ trong container:
    python -m app.cli "Ai được phê duyệt hạn mức tín dụng?" viewer
"""
import json
import sys

from . import docs_steps
from .main import embed_fn, qdrant

if __name__ == "__main__":
    query, role = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "viewer"
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(docs_steps.search(qdrant(), embed_fn, query, role), ensure_ascii=False, indent=1))
