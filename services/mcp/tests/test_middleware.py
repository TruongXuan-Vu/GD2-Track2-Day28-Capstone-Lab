from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from conftest import make_token
import mcp_actions.app as actions_module
import mcp_data.app as data_module
import mcp_knowledge.app as knowledge_module

ACCEPT = {"Accept": "application/json, text/event-stream"}

APP_FACTORIES = [
    pytest.param(data_module.create_app, id="data"),
    pytest.param(knowledge_module.create_app, id="knowledge"),
    pytest.param(actions_module.create_app, id="actions"),
]


def _headers(token: str | None = None, *, header_name: str = "Authorization") -> dict[str, str]:
    headers = dict(ACCEPT)
    if token is not None:
        headers[header_name] = f"Bearer {token}"
    return headers


@pytest.mark.parametrize("factory", APP_FACTORIES)
def test_health_and_metrics_public(factory, jwt_secret):
    with TestClient(factory()) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"
        metrics = client.get("/metrics")
        assert metrics.status_code == 200
        assert "day28_mcp_" in metrics.text


@pytest.mark.parametrize("factory", APP_FACTORIES)
def test_mcp_requires_token(factory, jwt_secret):
    with TestClient(factory()) as client:
        resp = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            headers=_headers(),
        )
        assert resp.status_code == 401
        resp = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            headers=_headers(make_token("viewer", secret="wrong-secret-0123456789abcdef0123456789abcdef")),
        )
        assert resp.status_code == 401


def test_viewer_denied_read_erp_with_403(jwt_secret):
    with TestClient(data_module.create_app()) as client:
        resp = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": {"name": "read_erp", "arguments": {"kind": "orders"}},
            },
            headers=_headers(make_token("viewer")),
        )
        assert resp.status_code == 403
        body = resp.json()
        assert body["error"]["code"] == -32003
        assert "read_erp" in body["error"]["message"]

        metrics = client.get("/metrics").text
        assert 'day28_mcp_tool_denied_total{role="viewer",server="data",tool="read_erp"}' in metrics


def test_viewer_allowed_describe_dataset(jwt_secret):
    with TestClient(data_module.create_app()) as client:
        resp = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 8,
                "method": "tools/call",
                "params": {"name": "describe_dataset", "arguments": {"name": "crm.accounts"}},
            },
            headers=_headers(make_token("viewer")),
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["result"]["isError"] is False
        text = body["result"]["content"][0]["text"]
        assert "crm.accounts" in text and "credit_vnd" in text


def test_viewer_denied_create_credit_request(jwt_secret):
    with TestClient(actions_module.create_app()) as client:
        resp = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 9,
                "method": "tools/call",
                "params": {
                    "name": "create_credit_request",
                    "arguments": {
                        "account_id": "C-1001",
                        "requested_vnd": 1000000,
                        "reason": "test",
                        "idempotency_key": "12345678",
                    },
                },
            },
            headers=_headers(make_token("viewer")),
        )
        assert resp.status_code == 403


def test_litellm_forwarded_header_accepted(jwt_secret):
    with TestClient(data_module.create_app()) as client:
        resp = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 10, "method": "tools/list", "params": {}},
            headers=_headers(make_token("analyst"), header_name="x-mcp-data-authorization"),
        )
        assert resp.status_code == 200
        names = [tool["name"] for tool in resp.json()["result"]["tools"]]
        assert set(names) == {
            "describe_dataset",
            "read_crm",
            "read_erp",
            "query_gold",
            "get_lineage",
        }


def test_tool_error_message_returned_to_model(jwt_secret):
    with TestClient(data_module.create_app()) as client:
        resp = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 11,
                "method": "tools/call",
                "params": {"name": "read_erp", "arguments": {"kind": "invalid_kind"}},
            },
            headers=_headers(make_token("analyst")),
        )
        assert resp.status_code == 200
        result = resp.json()["result"]
        assert result["isError"] is True
        assert "kind không hợp lệ" in result["content"][0]["text"]


def test_knowledge_tools_listed(jwt_secret):
    with TestClient(knowledge_module.create_app()) as client:
        resp = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 12, "method": "tools/list", "params": {}},
            headers=_headers(make_token("research")),
        )
        assert resp.status_code == 200
        names = {tool["name"] for tool in resp.json()["result"]["tools"]}
        assert names == {"search_documents", "get_document"}
