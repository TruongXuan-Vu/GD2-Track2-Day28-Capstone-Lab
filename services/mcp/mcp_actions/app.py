"""mcp-actions: 1 tool ghi duy nhất - create_credit_request (idempotent, chỉ INSERT ERP)."""

from __future__ import annotations

import asyncio
import hashlib
from typing import Any

from mcp.server.mcpserver import MCPServer
from psycopg import errors as pg_errors

from common.db import connect
from common.metrics import Metrics, tool_scope
from common.server import build_http_app
from common.validation import (
    validate_account_id,
    validate_idempotency_key,
    validate_reason,
    validate_requested_vnd,
)

SERVER_NAME = "actions"

REQUEST_ID_MODULUS = 10**12


def request_id_from_key(idempotency_key: str) -> str:
    """Sinh mã R-<số> xác định từ idempotency_key (ổn định giữa các process)."""
    digest = hashlib.sha256(idempotency_key.encode("utf-8")).digest()
    number = int.from_bytes(digest[:8], "big") % REQUEST_ID_MODULUS
    return f"R-{number}"


def _result(request_id: str, status: str, *, created: bool, replay: bool) -> dict[str, Any]:
    return {
        "request_id": request_id,
        "status": status,
        "created": created,
        "idempotent_replay": replay,
    }


def create_request_sync(account_id: str, requested_vnd: int, reason: str, idempotency_key: str) -> dict[str, Any]:
    """Ghi erp.credit_requests idempotent trong một transaction."""
    request_id = request_id_from_key(idempotency_key)
    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, status FROM erp.credit_requests WHERE idempotency_key = %s",
                (idempotency_key,),
            )
            existing = cur.fetchone()
            if existing is not None:
                return _result(existing["id"], existing["status"], created=False, replay=True)

            cur.execute("SELECT id FROM crm.accounts WHERE id = %s", (account_id,))
            if cur.fetchone() is None:
                raise ValueError(f"Tài khoản {account_id} không tồn tại")

            try:
                cur.execute(
                    """
                    INSERT INTO erp.credit_requests
                        (id, account_id, requested_vnd, reason, status, idempotency_key, updated_at)
                    VALUES (%s, %s, %s, %s, 'submitted', %s, now())
                    ON CONFLICT (idempotency_key) DO NOTHING
                    RETURNING id, status
                    """,
                    (request_id, account_id, requested_vnd, reason, idempotency_key),
                )
            except pg_errors.UniqueViolation as exc:
                conn.rollback()
                cur.execute(
                    "SELECT id, status FROM erp.credit_requests WHERE idempotency_key = %s",
                    (idempotency_key,),
                )
                existing = cur.fetchone()
                if existing is not None:
                    return _result(existing["id"], existing["status"], created=False, replay=True)
                raise ValueError(
                    "Không sinh được mã yêu cầu duy nhất từ idempotency_key, hãy dùng idempotency_key khác"
                ) from exc

            row = cur.fetchone()
            if row is not None:
                return _result(row["id"], row["status"], created=True, replay=False)

            # Request khác vừa chèn cùng idempotency_key (race): đọc lại bản ghi đó.
            cur.execute(
                "SELECT id, status FROM erp.credit_requests WHERE idempotency_key = %s",
                (idempotency_key,),
            )
            existing = cur.fetchone()
            if existing is not None:
                return _result(existing["id"], existing["status"], created=False, replay=True)
            raise RuntimeError("Không tạo được yêu cầu hạn mức")


def register_tools(server: MCPServer, metrics: Metrics) -> None:
    @server.tool(name="create_credit_request")
    async def create_credit_request(
        account_id: str,
        requested_vnd: int,
        reason: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        """Tạo yêu cầu nâng hạn mức tín dụng (ghi vào erp.credit_requests) theo kiểu idempotent.

        CHỈ gọi tool này khi người dùng đã nêu RÕ mã khách hàng (C-xxxx), số tiền VND
        và lý do. Câu hỏi nghiên cứu/tra cứu chính sách KHÔNG được tự động tạo yêu cầu.
        Người dùng phải được duyệt trước khi yêu cầu thực sự được ghi (agent-api bọc HITL).

        Gửi lại cùng yêu cầu: gọi lại tool này với cùng idempotency_key; hệ thống trả
        lại đúng yêu cầu cũ (created=false, idempotent_replay=true) và không tạo dòng mới.

        Tham số:
        - account_id: mã khách hàng dạng C-<số> và phải tồn tại trong CRM.
        - requested_vnd: số tiền đề nghị (số nguyên VND), 0 < requested_vnd <= 5.000.000.000.
        - reason: lý do nâng hạn mức (chuỗi không rỗng, tối đa 500 ký tự).
        - idempotency_key: khoá idempotent 8-80 ký tự, ổn định theo ý định yêu cầu.

        Quyền: analyst, admin. viewer và research bị từ chối.
        Trả về: {"request_id": "R-<số>", "status": "submitted", "created": bool,
                 "idempotent_replay": bool}.
        """
        with tool_scope("create_credit_request", metrics, server=SERVER_NAME):
            aid = validate_account_id(account_id)
            vnd = validate_requested_vnd(requested_vnd)
            rsn = validate_reason(reason)
            key = validate_idempotency_key(idempotency_key)
            return await asyncio.to_thread(create_request_sync, aid, vnd, rsn, key)


def create_app() -> Any:
    metrics = Metrics(SERVER_NAME)
    server = MCPServer(
        "mcp-actions",
        instructions="MCP server thực hiện hành động ghi duy nhất: tạo yêu cầu nâng hạn mức tín dụng.",
    )
    register_tools(server, metrics)
    return build_http_app(server, server_name=SERVER_NAME, metrics=metrics)


app = create_app()
