"""/tools/call: MCP từ chối -> 403, tool lạ -> 404, lỗi nghiệp vụ -> 422, mất kết nối -> 502.

Chạy trong image agent (cần fastapi, langchain, mcp):
  docker run --rm -v "$PWD/agent_stack:/app" -w /app vin-day28-agent-services:dev python -m unittest discover -s tests -p "test_*.py"
"""
import os
import unittest
from unittest.mock import AsyncMock, patch

for name in ("JWT_SECRET", "APPROVAL_SECRET", "AGENT_DB_DSN", "AGENT_LITELLM_API_KEY", "METRICS_TOKEN"):
    os.environ.setdefault(name, "test-only-" + name.lower())

from fastapi.testclient import TestClient  # noqa: E402

from day28 import agent  # noqa: E402
from day28.auth import User, require_user  # noqa: E402
from day28.clients import ServiceError, ToolDenied, ToolFailed, ToolNotFound, classify, error_text  # noqa: E402


class ClassifyTests(unittest.TestCase):
    def test_forbidden_message_is_denied(self):
        self.assertIsInstance(classify("FORBIDDEN: vai trò 'viewer' không có quyền gọi 'read_erp'", "read_erp"), ToolDenied)

    def test_unknown_tool_is_not_found(self):
        self.assertIsInstance(classify("Unknown tool: read_x", "read_x"), ToolNotFound)

    def test_other_error_is_failed(self):
        self.assertIsInstance(classify("account_id không hợp lệ", "read_crm"), ToolFailed)

    def test_error_text_walks_exception_groups(self):
        group = ExceptionGroup("tg", [RuntimeError("HTTP 403 Forbidden")])
        self.assertIn("403", error_text(group))


class DirectToolStatusTests(unittest.TestCase):
    def setUp(self):
        agent.app.dependency_overrides[require_user] = lambda: User(sub="analyst", role="analyst", token="t")
        self.client = TestClient(agent.app)  # không vào lifespan: không cần Postgres

    def tearDown(self):
        agent.app.dependency_overrides.clear()

    def call(self, error):
        with patch.object(agent, "invoke_tool", AsyncMock(side_effect=error)):
            return self.client.post("/tools/call", json={"tool": "read_crm", "args": {}})

    def test_status_mapping(self):
        cases = [(ToolDenied("x"), 403), (ToolNotFound("x"), 404), (ToolFailed("x"), 422), (ServiceError("x"), 502)]
        for error, status in cases:
            with self.subTest(error=type(error).__name__):
                self.assertEqual(self.call(error).status_code, status)

    def test_success_returns_result(self):
        with patch.object(agent, "invoke_tool", AsyncMock(return_value={"rows": []})):
            response = self.client.post("/tools/call", json={"tool": "read_crm", "args": {}})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"tool": "read_crm", "result": {"rows": []}})

    def test_unknown_tool_and_backend_denial(self):
        self.assertEqual(self.client.post("/tools/call", json={"tool": "nope", "args": {}}).status_code, 404)
        agent.app.dependency_overrides[require_user] = lambda: User(sub="viewer", role="viewer", token="t")
        self.assertEqual(self.client.post("/tools/call", json={"tool": "read_erp", "args": {}}).status_code, 403)

    def test_chat_path_still_returns_text_to_model(self):
        user = User(sub="analyst", role="analyst", token="t")
        with patch.object(agent, "invoke_tool", AsyncMock(side_effect=ToolDenied("bị chặn"))):
            text = self.run_async(agent.call_tool("read_crm", {}, user))
        self.assertTrue(text.startswith("TỪ CHỐI:"))

    @staticmethod
    def run_async(coro):
        import asyncio
        return asyncio.run(coro)


if __name__ == "__main__":
    unittest.main()
