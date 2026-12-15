import hashlib
import json
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import jwt
from pydantic import BaseModel, Field, field_validator

from .auth import ISSUER, required_env

APPROVAL_AUDIENCE = "vin-day28-mcp-actions"


class CreditRequest(BaseModel):
    account_id: str = Field(pattern=r"^C-[0-9]+$", max_length=32)
    requested_vnd: int = Field(gt=0, le=5_000_000_000)
    reason: str = Field(min_length=1, max_length=2000)

    @field_validator("reason")
    @classmethod
    def trim_reason(cls, reason: str) -> str:
        if not (value := reason.strip()):
            raise ValueError("Cần có lý do")
        return value


def normalized(text: str) -> str:
    stripped = "".join(c for c in unicodedata.normalize("NFD", text.casefold()) if not unicodedata.combining(c))
    return " ".join(stripped.replace("đ", "d").split())


AMOUNT = re.compile(r"(?<![\w-])(\d[\d.,]*)(?:\s*(ty|trieu|tr|nghin|ngan|vnd|dong))?\b")
MULTIPLIERS = {"ty": 10**9, "trieu": 10**6, "tr": 10**6, "nghin": 10**3, "ngan": 10**3}


def amount_matches(text: str, amount: int) -> bool:
    for match in AMOUNT.finditer(text):
        number, unit = match.groups()
        multiplier = MULTIPLIERS.get(unit, 1)
        if re.fullmatch(r"\d{1,3}([.,]\d{3})+", number):
            number = re.sub(r"[.,]", "", number)
        elif re.fullmatch(r"\d+([.,]\d+)?", number):
            number = number.replace(",", ".")
        else:
            continue
        if Decimal(number) * multiplier == amount:
            return True
    return False


def explicitly_requested(message: str, request: CreditRequest) -> bool:
    text = normalized(message)
    action = re.search(
        r"\b(tao|khoi tao|lap|gui|de xuat|de nghi|dang ky|mo)\b.{0,80}\b(yeu cau|de xuat|don)\b.{0,80}\bhan muc\b",
        text,
    )
    if action is None:
        return False
    prefix = text[:action.start()]
    if re.search(r"\b(tom tat|tim hieu|giai thich|phan tich|trich dan|huong dan|vi du)\b", prefix):
        return False
    if re.search(r"\b(khong|dung|chang)\b", prefix[-24:]):
        return False
    account = re.search(rf"(?<![\w-]){re.escape(request.account_id.casefold())}(?![\w-])", text)
    reason = normalized(request.reason).rstrip(".!?")
    return bool(
        account
        and reason
        and reason in text
        and amount_matches(text, request.requested_vnd)
    )


def approved_arguments(thread_key: str, sub: str, request: CreditRequest) -> tuple[dict, str]:
    digest = json.dumps([thread_key, request.model_dump()], ensure_ascii=False, sort_keys=True)
    key = hashlib.sha256(digest.encode()).hexdigest()
    args = {**request.model_dump(), "idempotency_key": key}
    now = datetime.now(timezone.utc)
    proof = jwt.encode(
        {
            "iss": ISSUER,
            "aud": APPROVAL_AUDIENCE,
            "iat": now,
            "exp": now + timedelta(minutes=2),
            "sub": sub,
            "action": "create_credit_request",
            "args": args,
        },
        required_env("APPROVAL_SECRET"),
        algorithm="HS256",
    )
    return args, proof


def verify_approval(proof: str, user_subject: str, args: dict, secret: str) -> None:
    claims = jwt.decode(
        proof, secret, algorithms=["HS256"], issuer=ISSUER, audience=APPROVAL_AUDIENCE,
        options={"require": ["exp", "sub", "action", "args"]},
    )
    if claims["sub"] != user_subject or claims["action"] != "create_credit_request" or claims["args"] != args:
        raise jwt.InvalidTokenError("Approval does not match the action")
