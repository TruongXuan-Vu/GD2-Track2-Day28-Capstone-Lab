"""mcp-data: 5 tool chỉ đọc (CRM/ERP qua Postgres, Gold/lineage qua API pipeline)."""

from __future__ import annotations

import asyncio
import os
from typing import Any

import httpx
from mcp.server.mcpserver import MCPServer

from common.db import query_rows
from common.metrics import Metrics, tool_scope
from common.server import build_http_app
from common.validation import (
    ERP_KINDS,
    GOLD_VIEWS,
    ORDER_STATUSES,
    CREDIT_REQUEST_STATUSES,
    SEGMENTS,
    validate_account_id,
    validate_enum,
    validate_limit,
    validate_optional_str,
)

SERVER_NAME = "data"

DATASETS: dict[str, dict[str, Any]] = {
    "crm.accounts": {
        "description": "Khách hàng trong CRM (một dòng mỗi khách hàng).",
        "columns": {
            "id": "text PK, dạng C-<số> (ví dụ C-1001)",
            "display_name": "text, tên công ty",
            "region": "text, vùng (8 vùng)",
            "segment": "text: sme | mid | enterprise",
            "status": "text: active | paused | pending",
            "credit_vnd": "bigint, hạn mức tín dụng (VND)",
            "updated_at": "timestamp",
        },
    },
    "erp.orders": {
        "description": "Đơn hàng trong ERP.",
        "columns": {
            "id": "text PK, dạng O-<số>",
            "account_id": "text FK -> crm.accounts.id",
            "amount_vnd": "bigint, giá trị đơn (VND)",
            "status": "text: draft | confirmed | paid",
            "updated_at": "timestamp",
        },
    },
    "erp.credit_requests": {
        "description": "Yêu cầu nâng hạn mức tín dụng trong ERP.",
        "columns": {
            "id": "text PK, dạng R-<số>",
            "account_id": "text FK -> crm.accounts.id",
            "requested_vnd": "bigint, số tiền đề nghị (VND)",
            "reason": "text, lý do",
            "status": "text: submitted | approved | rejected",
            "updated_at": "timestamp",
        },
    },
    "gold.account_facts": {
        "description": "Bảng Gold theo khách: hạn mức, số đơn xác nhận, tổng giá trị xác nhận, số yêu cầu mở. Truy vấn qua query_gold để có gold_version.",
        "columns": {
            "account_id": "text",
            "display_name": "text",
            "region": "text",
            "segment": "text: sme | mid | enterprise",
            "status": "text",
            "credit_vnd": "bigint",
            "confirmed_orders": "bigint, số đơn status confirmed hoặc paid",
            "confirmed_total_vnd": "bigint (tổng amount_vnd của đơn confirmed + paid)",
            "open_requests": "bigint, số credit_requests status submitted",
            "gold_version": "bigint, phiên bản Gold đã công bố",
            "published_at": "timestamp công bố",
        },
    },
    "gold.region_summary": {
        "description": "Tổng hợp Gold theo vùng. Truy vấn qua query_gold để có gold_version.",
        "columns": {
            "region": "text",
            "accounts": "bigint",
            "total_credit_vnd": "bigint",
            "confirmed_orders": "bigint",
            "confirmed_total_vnd": "bigint",
            "open_requests": "bigint",
            "gold_version": "bigint",
        },
    },
    "serving.account_features": {
        "description": "Bản sao Gold đã công bố trong Postgres serving (do bước publish ghi).",
        "columns": {
            "account_id": "text",
            "display_name": "text",
            "region": "text",
            "segment": "text: sme | mid | enterprise",
            "status": "text",
            "credit_vnd": "bigint",
            "confirmed_orders": "bigint, số đơn status confirmed hoặc paid",
            "confirmed_total_vnd": "bigint (tổng amount_vnd của đơn confirmed + paid)",
            "open_requests": "bigint, số credit_requests status submitted",
            "gold_version": "bigint, phiên bản Gold đã công bố",
            "published_at": "timestamp công bố",
        },
    },
}


def _pipeline_base_url() -> str:
    return os.environ.get("PIPELINE_URL", "http://pipeline:8000").rstrip("/")


async def _pipeline_get(path: str, params: dict[str, Any] | None = None) -> Any:
    token = os.environ.get("PIPELINE_TOKEN", "")
    if not token:
        raise RuntimeError("PIPELINE_TOKEN chưa được cấu hình cho mcp-data")
    url = f"{_pipeline_base_url()}{path}"
    headers = {"Authorization": f"Bearer {token}"}
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.get(url, params=params, headers=headers)
    except httpx.HTTPError as exc:
        raise RuntimeError(f"Không gọi được pipeline ({path}): {exc}") from exc
    if response.status_code >= 400:
        detail = response.text[:300]
        raise RuntimeError(f"pipeline trả lỗi HTTP {response.status_code} cho {path}: {detail}")
    try:
        return response.json()
    except ValueError as exc:
        raise RuntimeError(f"pipeline trả về không phải JSON cho {path}") from exc


def _extract_gold_version(payload: Any) -> Any:
    if isinstance(payload, dict):
        for key in ("gold_version", "version"):
            if payload.get(key) is not None:
                return payload[key]
        for key in ("publication", "manifest", "latest"):
            nested = payload.get(key)
            if isinstance(nested, dict):
                value = _extract_gold_version(nested)
                if value is not None:
                    return value
    return None


def register_tools(server: MCPServer, metrics: Metrics) -> None:
    @server.tool(name="describe_dataset")
    async def describe_dataset(name: str | None = None) -> dict[str, Any]:
        """Mô tả cấu trúc các dataset mà trợ lý được phép đọc (tên cột, kiểu, ý nghĩa).

        Dùng khi cần biết có những bảng/dataset nào và cột nào trước khi gọi read_crm,
        read_erp hoặc query_gold. Không trả dữ liệu bản ghi.

        Tham số:
        - name (tuỳ chọn): tên dataset, ví dụ "crm.accounts", "erp.orders",
          "erp.credit_requests", "gold.account_facts", "gold.region_summary".
          Bỏ trống để liệt kê tất cả.

        Quyền: mọi vai trò (viewer, analyst, admin, research).
        Trả về: {"datasets": {<tên>: {description, columns}}}; nếu truyền name thì
        {"dataset": <tên>, "description": ..., "columns": {...}}.
        """
        with tool_scope("describe_dataset", metrics, server=SERVER_NAME):
            if name is not None:
                if not isinstance(name, str):
                    raise ValueError("name phải là chuỗi")
                key = name.strip()
                if key not in DATASETS:
                    raise ValueError(
                        f"Không có dataset '{key}'. Dataset hợp lệ: {', '.join(sorted(DATASETS))}"
                    )
                return {"dataset": key, **DATASETS[key]}
            return {"datasets": DATASETS}

    @server.tool(name="read_crm")
    async def read_crm(
        account_id: str | None = None,
        region: str | None = None,
        segment: str | None = None,
        limit: int | None = None,
    ) -> dict[str, Any]:
        """Đọc thông tin khách hàng từ CRM (crm.accounts): tên, vùng, phân khúc, trạng thái, hạn mức tín dụng.

        Dùng khi người dùng hỏi về hạn mức tín dụng, vùng, phân khúc hoặc thông tin
        của một khách hàng cụ thể (mã C-xxxx).

        Tham số:
        - account_id (tuỳ chọn): mã khách dạng C-<số>, ví dụ "C-1001".
        - region (tuỳ chọn): lọc theo vùng (chuỗi).
        - segment (tuỳ chọn): sme | mid | enterprise.
        - limit (tuỳ chọn): số dòng tối đa 1..200 (mặc định 50).

        Quyền: viewer, analyst, admin. (research không được gọi.)
        Trả về: {"rows": [...], "count": <số dòng>} với credit_vnd tính bằng VND.
        """
        with tool_scope("read_crm", metrics, server=SERVER_NAME):
            aid = validate_account_id(account_id) if account_id is not None else None
            reg = validate_optional_str(region, "region")
            seg = validate_enum(segment, "segment", SEGMENTS)
            lim = validate_limit(limit, default=50, maximum=200)

            clauses: list[str] = []
            params: list[Any] = []
            if aid is not None:
                clauses.append("id = %s")
                params.append(aid)
            if reg is not None:
                clauses.append("region = %s")
                params.append(reg)
            if seg is not None:
                clauses.append("segment = %s")
                params.append(seg)
            where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
            sql = (
                "SELECT id, display_name, region, segment, status, credit_vnd, updated_at "
                f"FROM crm.accounts{where} ORDER BY id LIMIT %s"
            )
            params.append(lim)
            rows = await asyncio.to_thread(query_rows, sql, tuple(params))
            return {"rows": rows, "count": len(rows)}

    @server.tool(name="read_erp")
    async def read_erp(
        account_id: str | None = None,
        kind: str = "orders",
        status: str | None = None,
        limit: int | None = None,
    ) -> dict[str, Any]:
        """Đọc đơn hàng hoặc yêu cầu hạn mức từ ERP (erp.orders, erp.credit_requests).

        Dùng khi người dùng hỏi về đơn hàng, doanh số đơn hàng, hoặc các yêu cầu
        nâng hạn mức đã tạo của một khách hàng.

        Tham số:
        - account_id (tuỳ chọn): mã khách dạng C-<số>.
        - kind (tuỳ chọn): "orders" (mặc định) hoặc "credit_requests".
        - status (tuỳ chọn): với orders: draft|confirmed|paid;
          với credit_requests: submitted|approved|rejected.
        - limit (tuỳ chọn): số dòng tối đa 1..200 (mặc định 50).

        Quyền: analyst, admin. viewer và research bị từ chối.
        Trả về: {"kind": kind, "rows": [...], "count": <số dòng>}.
        """
        with tool_scope("read_erp", metrics, server=SERVER_NAME):
            aid = validate_account_id(account_id) if account_id is not None else None
            k = validate_enum(kind, "kind", ERP_KINDS, optional=False)
            if k == "orders":
                st = validate_enum(status, "status", ORDER_STATUSES)
                select_cols = "id, account_id, amount_vnd, status, updated_at"
                table = "erp.orders"
            else:
                st = validate_enum(status, "status", CREDIT_REQUEST_STATUSES)
                select_cols = "id, account_id, requested_vnd, reason, status, updated_at"
                table = "erp.credit_requests"
            lim = validate_limit(limit, default=50, maximum=200)

            clauses: list[str] = []
            params: list[Any] = []
            if aid is not None:
                clauses.append("account_id = %s")
                params.append(aid)
            if st is not None:
                clauses.append("status = %s")
                params.append(st)
            where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
            sql = f"SELECT {select_cols} FROM {table}{where} ORDER BY id LIMIT %s"
            params.append(lim)
            rows = await asyncio.to_thread(query_rows, sql, tuple(params))
            return {"kind": k, "rows": rows, "count": len(rows)}

    @server.tool(name="query_gold")
    async def query_gold(view: str = "account_facts", account_id: str | None = None) -> dict[str, Any]:
        """Truy vấn dữ liệu Gold đã công bố qua API pipeline, kèm phiên bản gold_version.

        Dùng khi người dùng hỏi số liệu tổng hợp/doanh thu xác nhận từ lakehouse Gold
        hoặc cần dẫn chứng phiên bản dữ liệu (gold_version).

        Tham số:
        - view: "account_facts" (mặc định, theo khách) hoặc "region_summary" (theo vùng).
        - account_id: bắt buộc khi view="account_facts", dạng C-<số>.

        Quyền: viewer, analyst, admin. (research không được gọi.)
        Trả về: {"view": ..., "gold_version": <phiên bản Gold>, "data": <dữ liệu từ pipeline>};
        với account_facts có thêm "account_id".
        """
        with tool_scope("query_gold", metrics, server=SERVER_NAME):
            v = validate_enum(view, "view", GOLD_VIEWS, optional=False)
            aid = validate_account_id(account_id) if account_id is not None else None

            publication = await _pipeline_get("/publication")
            gold_version = _extract_gold_version(publication)
            if gold_version is None:
                raise RuntimeError("Không đọc được gold_version từ /publication của pipeline")

            if v == "account_facts":
                if aid is None:
                    raise ValueError("account_id là bắt buộc khi view='account_facts'")
                data = await _pipeline_get(f"/facts/{aid}")
                data_version = _extract_gold_version(data)
                if data_version is not None:
                    gold_version = data_version
                return {
                    "view": v,
                    "account_id": aid,
                    "gold_version": gold_version,
                    "data": data,
                }

            data = await _pipeline_get("/gold/region_summary")
            data_version = _extract_gold_version(data)
            if data_version is not None:
                gold_version = data_version
            return {"view": v, "gold_version": gold_version, "data": data}

    @server.tool(name="get_lineage")
    async def get_lineage(limit: int | None = None) -> dict[str, Any]:
        """Lấy các sự kiện lineage (OpenLineage RunEvent) gần nhất của pipeline.

        Dùng khi người dùng hỏi dữ liệu được tạo/cập nhật bởi bước nào, khi nào,
        hoặc cần dẫn chứng nguồn gốc số liệu.

        Tham số:
        - limit (tuỳ chọn): số sự kiện gần nhất, 1..200 (mặc định 50).

        Quyền: viewer, analyst, admin. (research không được gọi.)
        Trả về: {"events": [...], "count": <số sự kiện>}.
        """
        with tool_scope("get_lineage", metrics, server=SERVER_NAME):
            lim = validate_limit(limit, default=50, maximum=200)
            data = await _pipeline_get("/lineage/events", params={"limit": lim})
            if isinstance(data, list):
                return {"events": data, "count": len(data)}
            if isinstance(data, dict):
                events = data.get("events")
                if isinstance(events, list):
                    return {**data, "events": events, "count": len(events)}
                return data
            return {"events": data, "count": None}


def create_app() -> Any:
    metrics = Metrics(SERVER_NAME)
    server = MCPServer(
        "mcp-data",
        instructions="MCP server đọc dữ liệu CRM/ERP và Gold/lineage cho trợ lý dữ liệu nội bộ.",
    )
    register_tools(server, metrics)
    return build_http_app(server, server_name=SERVER_NAME, metrics=metrics)


app = create_app()
