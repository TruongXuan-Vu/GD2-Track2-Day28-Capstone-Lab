"""Dựng ASGI app cho MCP server: streamable HTTP + middleware JWT + /health + /metrics."""

from __future__ import annotations

import json
import logging
from typing import Any, Awaitable, Callable

from starlette.responses import JSONResponse, Response

from .auth import AuthError, current_claims, extract_bearer_token, verify_token
from .metrics import Metrics
from .rbac import TOOL_ROLES, role_allowed

logger = logging.getLogger("mcp.server")

ASGIApp = Callable[[dict[str, Any], Callable[[], Awaitable[dict[str, Any]]], Callable[[dict[str, Any]], Awaitable[None]]], Awaitable[None]]


def _headers_to_dict(raw_headers: list[tuple[bytes, bytes]]) -> dict[str, str]:
    return {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in raw_headers}


async def _send_json(send: Callable[[dict[str, Any]], Awaitable[None]], status: int, payload: Any, extra_headers: list[tuple[bytes, bytes]] | None = None) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = [
        (b"content-type", b"application/json; charset=utf-8"),
        (b"content-length", str(len(body)).encode("ascii")),
    ]
    if extra_headers:
        headers.extend(extra_headers)
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


def _jsonrpc_forbidden(request_id: Any, tool: str, role: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {
            "code": -32003,
            "message": f"FORBIDDEN: vai trò '{role}' không có quyền gọi '{tool}'",
        },
    }


class JWTAuthMiddleware:
    """Pure ASGI middleware: verify JWT cho mọi request trừ /health, /metrics.

    Đồng thời chặn sớm tools/call không đủ quyền với HTTP 403 (JSON-RPC error),
    trước khi request tới MCP session manager; tool function vẫn kiểm lại lần nữa.
    """

    def __init__(self, app: ASGIApp, *, server_name: str, metrics: Metrics) -> None:
        self.app = app
        self.server_name = server_name
        self.metrics = metrics

    async def __call__(self, scope: dict[str, Any], receive: Callable[[], Awaitable[dict[str, Any]]], send: Callable[[dict[str, Any]], Awaitable[None]]) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "") or "/"
        method = (scope.get("method") or "GET").upper()
        headers = _headers_to_dict(scope.get("headers") or [])

        if path in ("/health", "/metrics"):
            await self.app(scope, receive, send)
            return

        token = extract_bearer_token(headers, server_name=self.server_name)
        if not token:
            await _send_json(send, 401, {"detail": "Thiếu Authorization Bearer token"}, [(b"www-authenticate", b"Bearer")])
            return

        try:
            claims = verify_token(token)
        except AuthError as exc:
            await _send_json(send, 401, {"detail": f"Token không hợp lệ: {exc}"}, [(b"www-authenticate", b'Bearer error="invalid_token"')])
            return

        is_mcp_post = method == "POST" and path.rstrip("/") == "/mcp"
        if is_mcp_post:
            body = b""
            while True:
                message = await receive()
                if message["type"] == "http.request":
                    body += message.get("body", b"")
                    if not message.get("more_body", False):
                        break
                elif message["type"] == "http.disconnect":
                    return

            denied_response = self._check_jsonrpc_tool_calls(body, claims.role)
            if denied_response is not None:
                await _send_json(send, 403, denied_response)
                return

            sent = False

            async def replay_receive() -> dict[str, Any]:
                nonlocal sent
                if not sent:
                    sent = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return await receive()

            next_receive = replay_receive
        else:
            next_receive = receive

        reset_token = current_claims.set(claims)
        try:
            await self.app(scope, next_receive, send)
        finally:
            current_claims.reset(reset_token)

    def _check_jsonrpc_tool_calls(self, body: bytes, role: str) -> Any | None:
        """Trả payload JSON-RPC lỗi nếu body chứa tools/call bị cấm; ngược lại None."""
        if not body:
            return None
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None

        messages = payload if isinstance(payload, list) else [payload]
        denied: list[dict[str, Any]] = []
        for message in messages:
            if not isinstance(message, dict):
                continue
            if message.get("method") != "tools/call":
                continue
            params = message.get("params")
            if not isinstance(params, dict):
                continue
            tool = params.get("name")
            if not isinstance(tool, str):
                continue
            if tool in TOOL_ROLES and not role_allowed(tool, role):
                self.metrics.tool_denied.labels(server=self.server_name, tool=tool, role=role).inc()
                self.metrics.tool_calls.labels(server=self.server_name, tool=tool, outcome="denied").inc()
                denied.append(_jsonrpc_forbidden(message.get("id"), tool, role))
            elif tool not in TOOL_ROLES:
                # Tool lạ: để MCP trả lỗi tool not found.
                continue

        if not denied:
            return None
        if isinstance(payload, list):
            return denied
        return denied[0]


def build_http_app(mcp_server: Any, *, server_name: str, metrics: Metrics, streamable_http_path: str = "/mcp") -> ASGIApp:
    """Gắn /health, /metrics và middleware auth lên MCP server, trả ASGI app."""
    from starlette.requests import Request

    @mcp_server.custom_route("/health", methods=["GET"])
    async def health(_: Request) -> Response:
        return JSONResponse({"status": "ok", "service": f"mcp-{server_name}"})

    @mcp_server.custom_route("/metrics", methods=["GET"])
    async def metrics_endpoint(_: Request) -> Response:
        return Response(metrics.render(), media_type=metrics.content_type)

    starlette_app = mcp_server.streamable_http_app(
        streamable_http_path=streamable_http_path,
        json_response=True,
        stateless_http=True,
        host="0.0.0.0",
    )
    return JWTAuthMiddleware(starlette_app, server_name=server_name, metrics=metrics)
