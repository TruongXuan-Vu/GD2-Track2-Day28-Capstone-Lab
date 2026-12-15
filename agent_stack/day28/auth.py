import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from secrets import compare_digest
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

ISSUER = "vin-day28"
bearer = HTTPBearer(auto_error=False)
Credentials = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]


def required_env(name: str) -> str:
    if not (value := os.getenv(name)):
        raise RuntimeError(f"Missing environment variable: {name}")
    return value


@dataclass(frozen=True)
class User:
    sub: str
    role: str
    token: str


def issue_user_token(sub: str, role: str, ttl: int = 1800) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {"iss": ISSUER, "sub": sub, "role": role, "iat": now, "exp": now + timedelta(seconds=ttl)},
        required_env("JWT_SECRET"),
        algorithm="HS256",
    )


def require_user(credentials: Credentials) -> User:
    if credentials is None:
        raise HTTPException(401, "Bearer token is required", {"WWW-Authenticate": "Bearer"})
    try:
        claims = jwt.decode(
            credentials.credentials,
            required_env("JWT_SECRET"),
            algorithms=["HS256"],
            issuer=ISSUER,
            options={"require": ["exp", "sub", "role"]},
        )
    except jwt.InvalidTokenError:
        raise HTTPException(401, "Invalid bearer token", {"WWW-Authenticate": "Bearer"}) from None
    if not claims["sub"] or claims["role"] not in ("viewer", "analyst", "admin"):
        raise HTTPException(403, "Role cannot use the agent API")
    return User(claims["sub"], claims["role"], credentials.credentials)


def authenticate_service(header: str | None, secret_name: str) -> None:
    scheme, _, token = (header or "").partition(" ")
    if scheme.lower() != "bearer" or not compare_digest(token.encode(), required_env(secret_name).encode()):
        raise HTTPException(401, "Invalid service credential", {"WWW-Authenticate": "Bearer"})


def require_metrics(credentials: Credentials) -> None:
    header = f"Bearer {credentials.credentials}" if credentials else None
    authenticate_service(header, "METRICS_TOKEN")
