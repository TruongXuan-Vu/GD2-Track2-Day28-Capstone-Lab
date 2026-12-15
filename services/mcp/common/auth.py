"""Xác thực JWT HS256 dùng chung (docs/API-SPEC.md).

- iss = "vin-day28"
- claims bắt buộc: sub, role, exp
- role thuộc {viewer, analyst, admin, research}
- thuật toán cố định HS256, không chấp nhận "none"
"""

from __future__ import annotations

import os
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Mapping

import jwt
from jwt import InvalidTokenError

from .rbac import KNOWN_ROLES

JWT_ALGORITHM = "HS256"
DEFAULT_ISSUER = "vin-day28"


class AuthError(Exception):
    """Token thiếu, sai chữ ký, hết hạn, sai issuer hoặc thiếu claim."""


@dataclass(frozen=True)
class Claims:
    sub: str
    role: str
    exp: int
    raw: dict[str, Any]


# Claims của request hiện tại, được middleware set trước khi gọi MCP tool.
current_claims: ContextVar[Claims | None] = ContextVar("current_claims", default=None)


def get_current_claims() -> Claims | None:
    return current_claims.get()


def verify_token(
    token: str,
    *,
    secret: str | None = None,
    issuer: str | None = None,
) -> Claims:
    """Verify JWT và trả về claims đã kiểm."""
    secret = secret if secret is not None else os.environ.get("JWT_SECRET", "")
    issuer = issuer if issuer is not None else os.environ.get("JWT_ISSUER", DEFAULT_ISSUER)

    if not secret:
        raise AuthError("JWT_SECRET chưa được cấu hình")
    if not token or not isinstance(token, str):
        raise AuthError("Thiếu token")

    try:
        payload = jwt.decode(
            token,
            secret,
            algorithms=[JWT_ALGORITHM],
            issuer=issuer,
            options={
                "require": ["exp", "sub", "role"],
                "verify_signature": True,
                "verify_exp": True,
                "verify_iss": True,
                "verify_aud": False,
            },
        )
    except InvalidTokenError as exc:
        raise AuthError(str(exc)) from exc

    sub = payload.get("sub")
    role = payload.get("role")
    if not isinstance(sub, str) or not sub.strip():
        raise AuthError("Claim sub không hợp lệ")
    if not isinstance(role, str) or role not in KNOWN_ROLES:
        raise AuthError(f"Role không hợp lệ: {role!r}")

    return Claims(sub=sub, role=role, exp=int(payload["exp"]), raw=payload)


def extract_bearer_token(headers: Mapping[str, str], *, server_name: str) -> str | None:
    """Lấy token từ header Authorization hoặc x-mcp-<server>-authorization.

    LiteLLM có thể chuyển tiếp JWT qua header x-mcp-<server>-authorization;
    khi gọi trực tiếp MCP dùng Authorization: Bearer <jwt>.
    """
    keys = [
        "authorization",
        f"x-mcp-{server_name}-authorization",
        f"x-mcp-mcp-{server_name}-authorization",
    ]
    lowered = {str(k).lower(): v for k, v in headers.items()}
    for key in keys:
        value = lowered.get(key)
        if value:
            value = value.strip()
            if value.lower().startswith("bearer "):
                value = value[7:].strip()
            if value:
                return value
    return None
