"""Kết nối Postgres cho mcp-data / mcp-actions (role agent_app)."""

from __future__ import annotations

import os
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any
from uuid import UUID

import psycopg
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row


def db_connect_kwargs() -> dict[str, Any]:
    """Đọc cấu hình kết nối từ env.

    Hỗ trợ MCP_DB_DSN đầy đủ, hoặc các biến PGHOST/PGPORT/PGDATABASE/
    MCP_DB_USER/APP_DB_PASSWORD (mặc định user agent_app, db capstone).
    """
    dsn = os.environ.get("MCP_DB_DSN")
    if dsn:
        return {"conninfo": dsn, "row_factory": dict_row}
    kwargs = {
        "host": os.environ.get("PGHOST", "postgres"),
        "port": os.environ.get("PGPORT", "5432"),
        "dbname": os.environ.get("PGDATABASE", "capstone"),
        "user": os.environ.get("MCP_DB_USER", os.environ.get("PGUSER", "agent_app")),
        "password": os.environ.get("APP_DB_PASSWORD", os.environ.get("PGPASSWORD", "")),
    }
    return {"conninfo": make_conninfo(**kwargs), "row_factory": dict_row}


def connect() -> psycopg.Connection:
    kwargs = db_connect_kwargs()
    return psycopg.connect(**kwargs)


def json_safe(value: Any) -> Any:
    """Chuyển giá trị Postgres sang kiểu JSON được (datetime, Decimal, UUID...)."""
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    return value


def rows_to_json(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [json_safe(dict(row)) for row in rows]


def query_rows(sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    """Chạy SELECT (đồng bộ) và trả list dict đã chuyển JSON-safe."""
    with connect() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, params)
            rows = cur.fetchall() if cur.description else []
    return rows_to_json(list(rows))
