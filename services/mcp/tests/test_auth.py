from __future__ import annotations

import time

import jwt
import pytest

from common.auth import AuthError, extract_bearer_token, verify_token
from conftest import TEST_JWT_SECRET, make_token


def test_verify_valid_token():
    token = make_token("analyst", sub="alice")
    claims = verify_token(token, secret=TEST_JWT_SECRET, issuer="vin-day28")
    assert claims.sub == "alice"
    assert claims.role == "analyst"


@pytest.mark.parametrize("role", ["viewer", "analyst", "admin", "research"])
def test_all_known_roles_accepted(role):
    claims = verify_token(make_token(role), secret=TEST_JWT_SECRET, issuer="vin-day28")
    assert claims.role == role


def test_expired_token_rejected():
    with pytest.raises(AuthError):
        verify_token(make_token(exp_offset=-10), secret=TEST_JWT_SECRET, issuer="vin-day28")


def test_wrong_issuer_rejected():
    with pytest.raises(AuthError):
        verify_token(make_token(issuer="other"), secret=TEST_JWT_SECRET, issuer="vin-day28")


def test_missing_issuer_rejected():
    token = jwt.encode(
        {"sub": "u", "role": "viewer", "iat": int(time.time()), "exp": int(time.time()) + 60},
        TEST_JWT_SECRET,
        algorithm="HS256",
    )
    with pytest.raises(AuthError):
        verify_token(token, secret=TEST_JWT_SECRET, issuer="vin-day28")


def test_wrong_secret_rejected():
    with pytest.raises(AuthError):
        verify_token(make_token(), secret="another-secret-0123456789abcdef0123456789abcdef", issuer="vin-day28")


def test_unknown_role_rejected():
    with pytest.raises(AuthError):
        verify_token(make_token("root"), secret=TEST_JWT_SECRET, issuer="vin-day28")


def test_missing_role_claim_rejected():
    token = jwt.encode(
        {"iss": "vin-day28", "sub": "u", "exp": int(time.time()) + 60},
        TEST_JWT_SECRET,
        algorithm="HS256",
    )
    with pytest.raises(AuthError):
        verify_token(token, secret=TEST_JWT_SECRET, issuer="vin-day28")


def test_alg_none_rejected():
    token = jwt.encode(
        {"iss": "vin-day28", "sub": "u", "role": "viewer", "exp": int(time.time()) + 60},
        key="",
        algorithm="none",
    )
    with pytest.raises(AuthError):
        verify_token(token, secret=TEST_JWT_SECRET, issuer="vin-day28")


def test_extract_bearer_from_authorization():
    assert extract_bearer_token({"Authorization": "Bearer abc"}, server_name="data") == "abc"


def test_extract_bearer_from_litellm_forwarded_header():
    assert extract_bearer_token({"x-mcp-data-authorization": "Bearer xyz"}, server_name="data") == "xyz"
    assert extract_bearer_token({"x-mcp-mcp-data-authorization": "xyz"}, server_name="data") == "xyz"
