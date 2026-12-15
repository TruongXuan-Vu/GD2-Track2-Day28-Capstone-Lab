"""Tự kiểm init_env: python scripts/test_init_env.py (hoặc pytest)."""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from init_env import DATA_SECRETS, fill  # noqa: E402


def test_fill_keeps_existing_and_is_idempotent():
    src = "# chú thích\nPG_ADMIN_PASSWORD=giu-nguyen\nCDC_PASSWORD=\nJWT_SECRET=\n"
    once, made = fill(src)
    assert "PG_ADMIN_PASSWORD=giu-nguyen" in once and "# chú thích" in once
    assert "JWT_SECRET=\n" in once  # biến vùng khác không bị đụng
    assert "PG_ADMIN_PASSWORD" not in made and set(made) == set(DATA_SECRETS) - {"PG_ADMIN_PASSWORD"}
    for name in made:
        value = [l for l in once.splitlines() if l.startswith(name + "=")][0].split("=", 1)[1]
        assert len(value) >= 24
    twice, made2 = fill(once)
    assert twice == once and made2 == []


if __name__ == "__main__":
    test_fill_keeps_existing_and_is_idempotent()
    print("OK")
