import asyncio
import json
import os
from uuid import uuid4

import httpx
from langchain_openai import ChatOpenAI
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from .auth import required_env

TOOL_SERVERS = {
    "describe_dataset": "mcp_data",
    "read_crm": "mcp_data",
    "read_erp": "mcp_data",
    "query_gold": "mcp_data",
    "get_lineage": "mcp_data",
    "search_documents": "mcp_knowledge",
    "get_document": "mcp_knowledge",
    "create_credit_request": "mcp_actions",
}


class ServiceError(Exception):
    """Lỗi chung khi gọi dịch vụ (kết nối, tool xử lý lỗi). /tools/call -> 502."""


class ToolDenied(ServiceError):
    """MCP server từ chối theo vai trò trong JWT. /tools/call -> 403."""


class ToolNotFound(ServiceError):
    """MCP server không có tool này. /tools/call -> 404."""


class ToolFailed(ServiceError):
    """Tool chạy nhưng trả lỗi nghiệp vụ (tham số sai, khách không tồn tại). /tools/call -> 422."""


DENIED_MARKERS = ("forbidden", "403", "không có quyền", "từ chối")
NOT_FOUND_MARKERS = ("unknown tool", "tool not found", "not found")


def classify(text: str, name: str) -> ServiceError:
    """Phân loại lỗi MCP theo thông điệp (MCP SDK không mang mã HTTP qua LiteLLM)."""
    lowered = text.lower()
    if any(marker in lowered for marker in DENIED_MARKERS):
        return ToolDenied(f"Công cụ {name} từ chối: vai trò không có quyền.")
    if any(marker in lowered for marker in NOT_FOUND_MARKERS) and name.lower() in lowered:
        return ToolNotFound(f"Không có công cụ {name}.")
    return ToolFailed(f"Công cụ {name} không xử lý được yêu cầu.")


def error_text(error: BaseException) -> str:
    """Gom thông điệp của cả chuỗi ngoại lệ và ExceptionGroup (anyio bọc lỗi HTTP 403)."""
    parts, stack = [], [error]
    while stack:
        current = stack.pop()
        parts.append(f"{type(current).__name__}: {current}")
        stack.extend(getattr(current, "exceptions", ()))
        if current.__cause__ is not None:
            stack.append(current.__cause__)
    return " | ".join(parts)


def chat_model(key_name: str) -> ChatOpenAI:
    return ChatOpenAI(
        model="llm",
        base_url=os.getenv("LITELLM_BASE_URL", "http://litellm:4000/v1"),
        api_key=required_env(key_name),
        timeout=45,
        max_retries=0,
        use_responses_api=False,
    )


async def mcp_call(
    name: str, args: dict, user_token: str, key_name: str, approval: str | None = None
):
    if os.getenv("MCP_ENABLED") != "true":
        raise ServiceError("MCP chưa được kết nối trong cấu hình hiện tại.")
    server = TOOL_SERVERS[name]
    headers = {
        "x-litellm-api-key": f"Bearer {required_env(key_name)}",
        "x-mcp-servers": server,
        f"x-mcp-{server}-authorization": f"Bearer {user_token}",
    }
    if approval:
        headers[f"x-mcp-{server}-x-approval-token"] = approval
    url = os.getenv("LITELLM_MCP_URL", "http://litellm:4000/mcp")
    try:
        async with asyncio.timeout(25):
            async with streamablehttp_client(url, headers=headers) as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    result = await session.call_tool(f"{server}-{name}", args)
    except Exception as error:
        text = error_text(error)
        if any(marker in text.lower() for marker in DENIED_MARKERS):
            raise ToolDenied(f"Công cụ {name} từ chối: vai trò không có quyền.") from None
        raise ServiceError(f"Không kết nối được công cụ {name}.") from None
    if result.isError:
        raise classify(" ".join(getattr(item, "text", "") for item in result.content), name)
    if result.structuredContent is not None:
        return result.structuredContent
    values = []
    for item in result.content:
        if item.type == "text":
            try:
                values.append(json.loads(item.text))
            except ValueError:
                values.append(item.text)
    return values[0] if len(values) == 1 else values


async def sandbox_call(path: str, code: str | None = None):
    url = os.getenv("SANDBOX_URL", "http://sandbox-runner:8000")
    headers = {"Authorization": f"Bearer {required_env('SANDBOX_TOKEN')}"}
    try:
        async with httpx.AsyncClient(timeout=20, trust_env=False) as client:
            if code is None:
                response = await client.get(f"{url}{path}", headers=headers)
            else:
                response = await client.post(f"{url}{path}", headers=headers, json={"code": code})
            response.raise_for_status()
            return response.json()
    except (httpx.HTTPError, ValueError):
        raise ServiceError("Sandbox không xử lý được yêu cầu.") from None


async def research_call(question: str) -> dict:
    request_id = str(uuid4())
    payload = {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": "message/send",
        "params": {
            "message": {
                "kind": "message",
                "role": "user",
                "messageId": str(uuid4()),
                "parts": [{"kind": "text", "text": question}],
            },
            "configuration": {"blocking": True},
        },
    }
    headers = {"Authorization": f"Bearer {required_env('A2A_TOKEN')}"}
    url = os.getenv("RESEARCH_URL", "http://research-agent:8000/")
    try:
        async with httpx.AsyncClient(timeout=80, trust_env=False) as client:
            response = await client.post(url, json=payload, headers=headers)
            response.raise_for_status()
            task = response.json()["result"]
        if task["status"]["state"] != "completed":
            raise ServiceError("Research agent không hoàn thành được tác vụ.")
        artifacts = {
            artifact["name"]: artifact["parts"][0]["text"] for artifact in task.get("artifacts", [])
        }
        return {"answer": artifacts["answer"], "sources": json.loads(artifacts["sources"])}
    except (httpx.HTTPError, KeyError, TypeError, ValueError, IndexError):
        raise ServiceError("Không nhận được kết quả hợp lệ từ research agent.") from None
