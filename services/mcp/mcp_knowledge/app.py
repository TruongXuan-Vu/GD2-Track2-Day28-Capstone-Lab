"""mcp-knowledge: 2 tool tài liệu (embed qua LiteLLM alias embed + Qdrant lọc min_role)."""

from __future__ import annotations

import os
from typing import Any

import httpx
from mcp.server.mcpserver import MCPServer

from common.auth import get_current_claims
from common.metrics import Metrics, tool_scope
from common.rbac import allowed_doc_roles
from common.server import build_http_app
from common.validation import (
    DOC_CATEGORIES,
    validate_doc_id,
    validate_enum,
    validate_optional_str,
    validate_top_k,
)

SERVER_NAME = "knowledge"


def _litellm_url() -> str:
    return os.environ.get("LITELLM_URL", "http://litellm:4000").rstrip("/")


def _litellm_api_key() -> str:
    key = (
        os.environ.get("LITELLM_API_KEY")
        or os.environ.get("MCP_EMBED_API_KEY")
        or os.environ.get("LITELLM_MASTER_KEY")
        or ""
    )
    if not key:
        raise RuntimeError("Thiếu LITELLM_API_KEY (hoặc MCP_EMBED_API_KEY/LITELLM_MASTER_KEY) cho mcp-knowledge")
    return key


def _qdrant_url() -> str:
    return os.environ.get("QDRANT_URL", "http://qdrant:6333").rstrip("/")


def _qdrant_collection() -> str:
    return os.environ.get("QDRANT_COLLECTION", "docs")


def _qdrant_headers() -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    api_key = os.environ.get("QDRANT_API_KEY", "")
    if api_key:
        headers["api-key"] = api_key
    return headers


def _embed_model() -> str:
    return os.environ.get("EMBED_MODEL", "embed")


def _embed_dim() -> int:
    try:
        return int(os.environ.get("EMBED_DIM", "384"))
    except ValueError:
        return 384


async def embed_text(text: str) -> list[float]:
    """Gọi LiteLLM alias `embed` (vllm-embedding cục bộ) và kiểm số chiều."""
    url = f"{_litellm_url()}/v1/embeddings"
    headers = {"Authorization": f"Bearer {_litellm_api_key()}"}
    body = {"model": _embed_model(), "input": [text]}
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(url, headers=headers, json=body)
    except httpx.HTTPError as exc:
        raise RuntimeError(f"Không gọi được LiteLLM để embed: {exc}") from exc
    if response.status_code >= 400:
        detail = response.text[:300]
        raise RuntimeError(f"LiteLLM /v1/embeddings trả lỗi HTTP {response.status_code}: {detail}")
    try:
        data = response.json()
        vector = data["data"][0]["embedding"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise RuntimeError("Phản hồi embeddings của LiteLLM không đúng định dạng") from exc
    if not isinstance(vector, list) or len(vector) != _embed_dim():
        got = len(vector) if isinstance(vector, list) else type(vector).__name__
        raise RuntimeError(f"Vector embedding sai số chiều: nhận {got}, cần {_embed_dim()}")
    return [float(x) for x in vector]


def role_filter(role: str, category: str | None = None) -> dict[str, Any]:
    """Filter Qdrant lọc min_role NGAY TRONG truy vấn (không lọc sau)."""
    allowed = list(allowed_doc_roles(role))
    if not allowed:
        raise PermissionError(f"TỪ CHỐI: vai trò '{role}' không được đọc tài liệu")
    must: list[dict[str, Any]] = [
        {"key": "min_role", "match": {"any": allowed}},
    ]
    if category:
        must.append({"key": "category", "match": {"value": category}})
    return {"must": must}


async def qdrant_search(vector: list[float], *, limit: int, filter_: dict[str, Any]) -> list[dict[str, Any]]:
    url = f"{_qdrant_url()}/collections/{_qdrant_collection()}/points/search"
    body = {
        "vector": vector,
        "limit": limit,
        "with_payload": True,
        "with_vector": False,
        "filter": filter_,
    }
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.post(url, headers=_qdrant_headers(), json=body)
    except httpx.HTTPError as exc:
        raise RuntimeError(f"Không gọi được Qdrant: {exc}") from exc
    if response.status_code >= 400:
        detail = response.text[:300]
        raise RuntimeError(f"Qdrant trả lỗi HTTP {response.status_code}: {detail}")
    try:
        result = response.json().get("result", [])
    except ValueError as exc:
        raise RuntimeError("Qdrant trả về không phải JSON") from exc
    return result if isinstance(result, list) else []


async def qdrant_scroll(filter_: dict[str, Any], *, limit: int = 1) -> list[dict[str, Any]]:
    url = f"{_qdrant_url()}/collections/{_qdrant_collection()}/points/scroll"
    body = {
        "filter": filter_,
        "limit": limit,
        "with_payload": True,
        "with_vector": False,
    }
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.post(url, headers=_qdrant_headers(), json=body)
    except httpx.HTTPError as exc:
        raise RuntimeError(f"Không gọi được Qdrant: {exc}") from exc
    if response.status_code >= 400:
        detail = response.text[:300]
        raise RuntimeError(f"Qdrant trả lỗi HTTP {response.status_code}: {detail}")
    try:
        result = response.json().get("result", {})
    except ValueError as exc:
        raise RuntimeError("Qdrant trả về không phải JSON") from exc
    points = result.get("points", []) if isinstance(result, dict) else []
    return points if isinstance(points, list) else []


def _doc_from_point(point: dict[str, Any], *, include_score: bool = False) -> dict[str, Any]:
    payload = point.get("payload") or {}
    doc = {
        "doc_id": payload.get("doc_id") or payload.get("id"),
        "title": payload.get("title"),
        "category": payload.get("category"),
        "min_role": payload.get("min_role"),
        "content": payload.get("content"),
    }
    if include_score and point.get("score") is not None:
        doc["score"] = point.get("score")
    return doc


def register_tools(server: MCPServer, metrics: Metrics) -> None:
    @server.tool(name="search_documents")
    async def search_documents(
        query: str,
        top_k: int | None = None,
        category: str | None = None,
    ) -> dict[str, Any]:
        """Tìm kiếm ngữ nghĩa tài liệu chính sách nội bộ (Qdrant `docs`), chỉ trả tài liệu đúng quyền vai trò.

        Dùng khi người dùng hỏi về chính sách, quy trình, điều kiện nâng hạn mức,
        trần tín dụng theo phân khúc, quyền dữ liệu... Luôn trích mã tài liệu [DOC-...]
        trong câu trả lời.

        Tham số:
        - query: câu hỏi/từ khoá tiếng Việt (bắt buộc, không rỗng).
        - top_k (tuỳ chọn): số kết quả 1..10 (mặc định 5).
        - category (tuỳ chọn): credit | order | data | ops | privacy | agent | vendor.

        Quyền: mọi vai trò (viewer, analyst, admin, research). Tài liệu có min_role
        cao hơn vai trò người gọi bị lọc ngay trong truy vấn Qdrant.
        Trả về: {"hits": [{doc_id, title, category, min_role, content, score}], "count": N}.
        """
        with tool_scope("search_documents", metrics, server=SERVER_NAME):
            claims = get_current_claims()
            assert claims is not None
            if not isinstance(query, str) or not query.strip():
                raise ValueError("query không được rỗng")
            q = query.strip()
            if len(q) > 2000:
                raise ValueError("query quá dài (tối đa 2000 ký tự)")
            k = validate_top_k(top_k, default=5, maximum=10)
            cat = validate_enum(category, "category", DOC_CATEGORIES)

            vector = await embed_text(q)
            filter_ = role_filter(claims.role, cat)
            points = await qdrant_search(vector, limit=k, filter_=filter_)
            hits = [_doc_from_point(p, include_score=True) for p in points]
            return {"hits": hits, "count": len(hits)}

    @server.tool(name="get_document")
    async def get_document(doc_id: str) -> dict[str, Any]:
        """Lấy toàn bộ nội dung một tài liệu chính sách theo mã DOC-<NHÓM>-<NN>.

        Dùng khi đã biết mã tài liệu (ví dụ từ search_documents hoặc người dùng cung cấp)
        và cần đọc đầy đủ nội dung. Tài liệu vượt quá quyền vai trò sẽ bị từ chối.

        Tham số:
        - doc_id: mã tài liệu dạng DOC-<NHÓM>-<NN>, ví dụ "DOC-CREDIT-01".

        Quyền: mọi vai trò (viewer, analyst, admin, research), nhưng chỉ đọc được
        tài liệu có min_role <= vai trò của mình.
        Trả về: {"doc_id", "title", "category", "min_role", "content"}.
        """
        with tool_scope("get_document", metrics, server=SERVER_NAME):
            claims = get_current_claims()
            assert claims is not None
            did = validate_doc_id(doc_id)
            allowed = list(allowed_doc_roles(claims.role))
            if not allowed:
                raise PermissionError(f"TỪ CHỐI: vai trò '{claims.role}' không được đọc tài liệu")

            filter_allowed = {
                "must": [
                    {"key": "doc_id", "match": {"value": did}},
                    {"key": "min_role", "match": {"any": allowed}},
                ]
            }
            points = await qdrant_scroll(filter_allowed, limit=1)
            if points:
                doc = _doc_from_point(points[0])
                return doc

            # Phân biệt không tồn tại vs tồn tại nhưng vượt quyền (không trả nội dung).
            filter_any = {"must": [{"key": "doc_id", "match": {"value": did}}]}
            any_points = await qdrant_scroll(filter_any, limit=1)
            if any_points:
                required = (any_points[0].get("payload") or {}).get("min_role")
                raise PermissionError(
                    f"TỪ CHỐI: tài liệu {did} yêu cầu min_role='{required}', vai trò hiện tại '{claims.role}' không đủ quyền"
                )
            raise ValueError(f"Không tìm thấy tài liệu {did}")


def create_app() -> Any:
    metrics = Metrics(SERVER_NAME)
    server = MCPServer(
        "mcp-knowledge",
        instructions="MCP server tìm kiếm tài liệu chính sách nội bộ có lọc theo vai trò.",
    )
    register_tools(server, metrics)
    return build_http_app(server, server_name=SERVER_NAME, metrics=metrics)


app = create_app()
