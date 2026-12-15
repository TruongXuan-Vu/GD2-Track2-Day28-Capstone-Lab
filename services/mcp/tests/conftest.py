from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import jwt
import pytest

MCP_ROOT = Path(__file__).resolve().parents[1]
if str(MCP_ROOT) not in sys.path:
    sys.path.insert(0, str(MCP_ROOT))

TEST_JWT_SECRET = "test-secret-0123456789abcdef0123456789abcdef"
os.environ.setdefault("JWT_SECRET", TEST_JWT_SECRET)
os.environ.setdefault("JWT_ISSUER", "vin-day28")


@pytest.fixture
def jwt_secret(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.setenv("JWT_ISSUER", "vin-day28")
    return TEST_JWT_SECRET


def make_token(role: str = "analyst", *, sub: str = "user-1", exp_offset: int = 600, issuer: str = "vin-day28", secret: str | None = None) -> str:
    now = int(time.time())
    payload = {
        "iss": issuer,
        "sub": sub,
        "role": role,
        "iat": now,
        "exp": now + exp_offset,
    }
    return jwt.encode(payload, secret or TEST_JWT_SECRET, algorithm="HS256")
