"""Kiểm tra tham số đầu vào cho các tool MCP."""

from __future__ import annotations

import re

ACCOUNT_ID_RE = re.compile(r"^C-\d+$")
DOC_ID_RE = re.compile(r"^DOC-[A-Z][A-Z0-9_]*-\d+$")

SEGMENTS = frozenset({"sme", "mid", "enterprise"})
ORDER_STATUSES = frozenset({"draft", "confirmed", "paid"})
CREDIT_REQUEST_STATUSES = frozenset({"submitted", "approved", "rejected"})
DOC_CATEGORIES = frozenset({"credit", "order", "data", "ops", "privacy", "agent", "vendor"})
GOLD_VIEWS = frozenset({"account_facts", "region_summary"})
ERP_KINDS = frozenset({"orders", "credit_requests"})

MAX_REQUESTED_VND = 5_000_000_000
MIN_IDEMPOTENCY_KEY_LEN = 8
MAX_IDEMPOTENCY_KEY_LEN = 80
MAX_REASON_LEN = 500


def validate_account_id(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("account_id phải là chuỗi dạng C-<số>")
    value = value.strip()
    if not ACCOUNT_ID_RE.fullmatch(value):
        raise ValueError("account_id không hợp lệ, cần dạng C-<số> (ví dụ C-1001)")
    return value


def validate_doc_id(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("doc_id phải là chuỗi dạng DOC-<NHÓM>-<NN>")
    value = value.strip()
    if not DOC_ID_RE.fullmatch(value):
        raise ValueError("doc_id không hợp lệ, cần dạng DOC-<NHÓM>-<NN> (ví dụ DOC-CREDIT-01)")
    return value


def validate_limit(value: object, *, default: int = 50, maximum: int = 200) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("limit phải là số nguyên")
    if value < 1 or value > maximum:
        raise ValueError(f"limit phải trong khoảng 1..{maximum}")
    return value


def validate_top_k(value: object, *, default: int = 5, maximum: int = 10) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("top_k phải là số nguyên")
    if value < 1 or value > maximum:
        raise ValueError(f"top_k phải trong khoảng 1..{maximum}")
    return value


def validate_optional_str(value: object, name: str, *, max_len: int = 200) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{name} phải là chuỗi")
    value = value.strip()
    if not value:
        raise ValueError(f"{name} không được rỗng")
    if len(value) > max_len:
        raise ValueError(f"{name} quá dài (tối đa {max_len} ký tự)")
    return value


def validate_enum(value: object, name: str, allowed: frozenset[str], *, optional: bool = True) -> str | None:
    if value is None:
        if optional:
            return None
        raise ValueError(f"{name} là bắt buộc")
    if not isinstance(value, str):
        raise ValueError(f"{name} phải là chuỗi")
    value = value.strip()
    if value not in allowed:
        raise ValueError(f"{name} không hợp lệ; giá trị cho phép: {', '.join(sorted(allowed))}")
    return value


def validate_requested_vnd(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("requested_vnd phải là số nguyên (VND)")
    if value <= 0:
        raise ValueError("requested_vnd phải lớn hơn 0")
    if value > MAX_REQUESTED_VND:
        raise ValueError(f"requested_vnd không được vượt quá {MAX_REQUESTED_VND:,} VND".replace(",", "."))
    return value


def validate_reason(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("reason phải là chuỗi")
    value = value.strip()
    if not value:
        raise ValueError("reason không được rỗng")
    if len(value) > MAX_REASON_LEN:
        raise ValueError(f"reason quá dài (tối đa {MAX_REASON_LEN} ký tự)")
    return value


def validate_idempotency_key(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("idempotency_key phải là chuỗi")
    if len(value) < MIN_IDEMPOTENCY_KEY_LEN or len(value) > MAX_IDEMPOTENCY_KEY_LEN:
        raise ValueError(
            f"idempotency_key phải có độ dài {MIN_IDEMPOTENCY_KEY_LEN}-{MAX_IDEMPOTENCY_KEY_LEN} ký tự"
        )
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ValueError("idempotency_key không được chứa ký tự điều khiển")
    return value
