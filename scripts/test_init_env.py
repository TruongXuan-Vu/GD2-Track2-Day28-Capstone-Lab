"""Tự kiểm init_env: python scripts/test_init_env.py (hoặc pytest)."""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from init_env import SECRETS, fill  # noqa: E402


def test_fill_keeps_existing_and_is_idempotent():
    src = "# chú thích\nPG_ADMIN_PASSWORD=giu-nguyen\nCDC_PASSWORD=\nLLM_API_KEY=\n"
    once, made = fill(src)
    assert "PG_ADMIN_PASSWORD=giu-nguyen" in once and "# chú thích" in once
    assert "LLM_API_KEY=\n" in once  # key nhà cung cấp không bị đụng
    assert "PG_ADMIN_PASSWORD" not in made and set(made) == set(SECRETS) - {"PG_ADMIN_PASSWORD"}
    for name in made:
        value = [l for l in once.splitlines() if l.startswith(name + "=")][0].split("=", 1)[1]
        assert len(value) >= 24
    assert len(dict(l.split("=", 1) for l in once.splitlines() if "LANGFUSE_ENCRYPTION_KEY=" in l)["LANGFUSE_ENCRYPTION_KEY"]) == 64
    assert dict(l.split("=", 1) for l in once.splitlines() if "LITELLM_MASTER_KEY=" in l)["LITELLM_MASTER_KEY"].startswith("sk-")
    twice, made2 = fill(once)
    assert twice == once and made2 == []


if __name__ == "__main__":
    test_fill_keeps_existing_and_is_idempotent()
    print("OK")
