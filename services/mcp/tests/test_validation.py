from __future__ import annotations

import pytest

from common.validation import (
    validate_account_id,
    validate_doc_id,
    validate_enum,
    validate_idempotency_key,
    validate_limit,
    validate_reason,
    validate_requested_vnd,
    validate_top_k,
)


def test_account_id():
    assert validate_account_id(" C-1001 ") == "C-1001"
    for bad in ["1001", "C-", "C-abc", "c-1001", "", None, 123]:
        with pytest.raises(ValueError):
            validate_account_id(bad)


def test_doc_id():
    assert validate_doc_id("DOC-VENDOR-07") == "DOC-VENDOR-07"
    assert validate_doc_id("DOC-CREDIT-01") == "DOC-CREDIT-01"
    for bad in ["DOC-01", "doc-credit-01", "DOC-credit-01", "", None]:
        with pytest.raises(ValueError):
            validate_doc_id(bad)


def test_limit_and_top_k():
    assert validate_limit(None) == 50
    assert validate_limit(1) == 1
    assert validate_limit(200) == 200
    for bad in [0, 201, -1, "10", True]:
        with pytest.raises(ValueError):
            validate_limit(bad)
    assert validate_top_k(None) == 5
    assert validate_top_k(10) == 10
    for bad in [0, 11, 2.5, False]:
        with pytest.raises(ValueError):
            validate_top_k(bad)


def test_enum():
    allowed = frozenset({"sme", "mid"})
    assert validate_enum(None, "segment", allowed) is None
    assert validate_enum("sme", "segment", allowed) == "sme"
    with pytest.raises(ValueError):
        validate_enum("enterprise", "segment", allowed)
    with pytest.raises(ValueError):
        validate_enum(None, "segment", allowed, optional=False)


def test_requested_vnd_bounds():
    assert validate_requested_vnd(1) == 1
    assert validate_requested_vnd(5_000_000_000) == 5_000_000_000
    for bad in [0, -1, 5_000_000_001, 1.5, "100", True, None]:
        with pytest.raises(ValueError):
            validate_requested_vnd(bad)


def test_reason():
    assert validate_reason("  lý do hợp lệ  ") == "lý do hợp lệ"
    for bad in ["", "   ", None, 123, "x" * 501]:
        with pytest.raises(ValueError):
            validate_reason(bad)


def test_idempotency_key():
    assert validate_idempotency_key("12345678") == "12345678"
    assert validate_idempotency_key("k" * 80) == "k" * 80
    for bad in ["1234567", "k" * 81, "", None, 12345678, "abc\ndefgh"]:
        with pytest.raises(ValueError):
            validate_idempotency_key(bad)
