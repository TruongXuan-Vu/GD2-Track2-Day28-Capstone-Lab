"""Metrics Prometheus cho từng MCP server (registry riêng để test không đụng nhau)."""

from __future__ import annotations

import time
from contextlib import contextmanager
from typing import Iterator

from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Histogram, generate_latest
from mcp.server.mcpserver.exceptions import ToolError

from .auth import Claims, get_current_claims
from .rbac import role_allowed


class Metrics:
    def __init__(self, server: str) -> None:
        self.server = server
        self.registry = CollectorRegistry()
        self.tool_calls = Counter(
            "day28_mcp_tool_calls_total",
            "Số lần gọi tool MCP theo server/tool/outcome",
            ["server", "tool", "outcome"],
            registry=self.registry,
        )
        self.tool_seconds = Histogram(
            "day28_mcp_tool_seconds",
            "Thời gian xử lý tool MCP",
            ["server", "tool"],
            registry=self.registry,
        )
        self.tool_denied = Counter(
            "day28_mcp_tool_denied_total",
            "Số lần tool bị từ chối theo vai trò",
            ["server", "tool", "role"],
            registry=self.registry,
        )

    def render(self) -> bytes:
        return generate_latest(self.registry)

    @property
    def content_type(self) -> str:
        return CONTENT_TYPE_LATEST


def require_role(tool: str, metrics: Metrics, *, server: str) -> Claims:
    """Lấy claims hiện tại và kiểm tra vai trò được gọi tool."""
    claims = get_current_claims()
    if claims is None:
        metrics.tool_denied.labels(server=server, tool=tool, role="anonymous").inc()
        raise PermissionError(f"TỪ CHỐI: chưa xác thực khi gọi {tool}")
    if not role_allowed(tool, claims.role):
        metrics.tool_denied.labels(server=server, tool=tool, role=claims.role).inc()
        raise PermissionError(f"TỪ CHỐI: vai trò '{claims.role}' không có quyền gọi '{tool}'")
    return claims


@contextmanager
def tool_scope(tool: str, metrics: Metrics, *, server: str) -> Iterator[Claims]:
    """Kiểm quyền + đo thời gian + đếm outcome cho một lần gọi tool."""
    claims = require_role(tool, metrics, server=server)
    start = time.perf_counter()
    outcome = "ok"
    try:
        yield claims
    except (ValueError, PermissionError, RuntimeError) as exc:
        # Lỗi đã lường trước: trả nguyên văn thông điệp cho mô hình đọc.
        outcome = "error"
        raise ToolError(str(exc)) from exc
    except Exception:
        outcome = "error"
        raise
    finally:
        metrics.tool_seconds.labels(server=server, tool=tool).observe(time.perf_counter() - start)
        metrics.tool_calls.labels(server=server, tool=tool, outcome=outcome).inc()
