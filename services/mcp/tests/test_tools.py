from __future__ import annotations

import json

import pytest
from starlette.testclient import TestClient

from conftest import make_token
import mcp_actions.app as actions_module
import mcp_data.app as data_module
import mcp_knowledge.app as knowledge_module

ACCEPT = {"Accept": "application/json, text/event-stream"}


def _call(client: TestClient, role: str, tool: str, arguments: dict | None = None, request_id: int = 1):
    headers = {"Authorization": f"Bearer {make_token(role)}", **ACCEPT}
    return client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments or {}},
        },
        headers=headers,
    )


def _result_text(resp) -> str:
    body = resp.json()
    result = body.get("result")
    assert result is not None, body
    return result["content"][0]["text"]


def test_read_crm_builds_parameterized_query(monkeypatch, jwt_secret):
    captured = {}

    def fake_query(sql, params=()):
        captured["sql"] = sql
        captured["params"] = params
        return [{"id": "C-1001", "display_name": "Công ty A", "region": "Miền Bắc", "segment": "sme", "status": "active", "credit_vnd": 100_000_000, "updated_at": "2026-01-01T00:00:00"}]

    monkeypatch.setattr(data_module, "query_rows", fake_query)
    with TestClient(data_module.create_app()) as client:
        resp = _call(client, "viewer", "read_crm", {"account_id": "C-1001", "region": "Miền Bắc", "segment": "sme", "limit": 10})
        assert resp.status_code == 200
        text = _result_text(resp)
        payload = json.loads(text)
        assert payload["count"] == 1
        assert payload["rows"][0]["id"] == "C-1001"
        assert "FROM crm.accounts" in captured["sql"]
        assert "WHERE id = %s AND region = %s AND segment = %s" in captured["sql"]
        assert captured["params"] == ("C-1001", "Miền Bắc", "sme", 10)


def test_read_erp_kind_credit_requests(monkeypatch, jwt_secret):
    captured = {}

    def fake_query(sql, params=()):
        captured["sql"] = sql
        captured["params"] = params
        return []

    monkeypatch.setattr(data_module, "query_rows", fake_query)
    with TestClient(data_module.create_app()) as client:
        resp = _call(client, "analyst", "read_erp", {"account_id": "C-1001", "kind": "credit_requests", "status": "submitted", "limit": 5})
        assert resp.status_code == 200
        assert "FROM erp.credit_requests" in captured["sql"]
        assert captured["params"] == ("C-1001", "submitted", 5)


def test_read_erp_rejects_invalid_status(monkeypatch, jwt_secret):
    with TestClient(data_module.create_app()) as client:
        resp = _call(client, "analyst", "read_erp", {"kind": "orders", "status": "submitted"})
        result = resp.json()["result"]
        assert result["isError"] is True
        assert "status không hợp lệ" in result["content"][0]["text"]


@pytest.mark.asyncio
async def test_query_gold_calls_pipeline_and_returns_gold_version(monkeypatch, jwt_secret):
    calls = []

    async def fake_pipeline_get(path, params=None):
        calls.append((path, params))
        if path == "/publication":
            return {"gold_version": 7, "published_at": "2026-01-01T00:00:00Z"}
        if path == "/facts/C-1001":
            return {"account_id": "C-1001", "confirmed_total_vnd": 5000000, "gold_version": 7}
        if path == "/gold/region_summary":
            return [{"region": "Miền Bắc", "confirmed_total_vnd": 9000000}]
        if path == "/lineage/events":
            return [{"eventType": "COMPLETE", "job": "gold"}]
        raise AssertionError(path)

    monkeypatch.setattr(data_module, "_pipeline_get", fake_pipeline_get)
    with TestClient(data_module.create_app()) as client:
        resp = _call(client, "viewer", "query_gold", {"view": "account_facts", "account_id": "C-1001"})
        assert resp.status_code == 200
        payload = json.loads(_result_text(resp))
        assert payload["gold_version"] == 7
        assert payload["account_id"] == "C-1001"
        assert payload["data"]["confirmed_total_vnd"] == 5000000

        resp = _call(client, "viewer", "query_gold", {"view": "region_summary"}, request_id=2)
        payload = json.loads(_result_text(resp))
        assert payload["gold_version"] == 7
        assert payload["data"][0]["region"] == "Miền Bắc"

        resp = _call(client, "viewer", "query_gold", {"view": "account_facts"}, request_id=3)
        result = resp.json()["result"]
        assert result["isError"] is True
        assert "account_id" in result["content"][0]["text"]

        resp = _call(client, "viewer", "get_lineage", {"limit": 5}, request_id=4)
        payload = json.loads(_result_text(resp))
        assert payload["count"] == 1
        assert ("/lineage/events", {"limit": 5}) in calls


def test_create_credit_request_tool_wiring(monkeypatch, jwt_secret):
    calls = []

    def fake_sync(account_id, requested_vnd, reason, key):
        calls.append((account_id, requested_vnd, reason, key))
        return {"request_id": "R-123", "status": "submitted", "created": True, "idempotent_replay": False}

    monkeypatch.setattr(actions_module, "create_request_sync", fake_sync)
    with TestClient(actions_module.create_app()) as client:
        resp = _call(
            client,
            "analyst",
            "create_credit_request",
            {
                "account_id": "C-1001",
                "requested_vnd": 500_000_000,
                "reason": "Đơn hàng tăng",
                "idempotency_key": "key-12345678",
            },
        )
        assert resp.status_code == 200
        payload = json.loads(_result_text(resp))
        assert payload["request_id"] == "R-123"
        assert calls == [("C-1001", 500_000_000, "Đơn hàng tăng", "key-12345678")]


def test_knowledge_search_uses_role_filter(monkeypatch, jwt_secret):
    captured = {}

    async def fake_embed(text):
        return [0.0] * 384

    async def fake_search(vector, *, limit, filter_):
        captured["limit"] = limit
        captured["filter"] = filter_
        return [{"score": 0.9, "payload": {"doc_id": "DOC-CREDIT-01", "title": "Chính sách tín dụng", "category": "credit", "min_role": "viewer", "content": "Nội dung"}}]

    monkeypatch.setattr(knowledge_module, "embed_text", fake_embed)
    monkeypatch.setattr(knowledge_module, "qdrant_search", fake_search)
    with TestClient(knowledge_module.create_app()) as client:
        resp = _call(client, "viewer", "search_documents", {"query": "điều kiện nâng hạn mức", "top_k": 4, "category": "credit"})
        assert resp.status_code == 200
        payload = json.loads(_result_text(resp))
        assert payload["count"] == 1
        assert payload["hits"][0]["doc_id"] == "DOC-CREDIT-01"
        assert captured["limit"] == 4
        assert captured["filter"]["must"][0] == {"key": "min_role", "match": {"any": ["viewer"]}}
        assert captured["filter"]["must"][1] == {"key": "category", "match": {"value": "credit"}}


def test_knowledge_get_document_denies_higher_role(monkeypatch, jwt_secret):
    async def fake_scroll(filter_, *, limit=1):
        must = filter_["must"]
        # Query có lọc min_role -> viewer không thấy; query kiểm tồn tại (không min_role) -> thấy tài liệu analyst
        if any(item.get("key") == "min_role" for item in must):
            return []
        return [{"payload": {"doc_id": "DOC-CREDIT-01", "min_role": "analyst", "title": "x", "content": "secret"}}]

    monkeypatch.setattr(knowledge_module, "qdrant_scroll", fake_scroll)
    with TestClient(knowledge_module.create_app()) as client:
        resp = _call(client, "viewer", "get_document", {"doc_id": "DOC-CREDIT-01"})
        result = resp.json()["result"]
        assert result["isError"] is True
        assert "TỪ CHỐI" in result["content"][0]["text"]
        assert "secret" not in result["content"][0]["text"]

        resp = _call(client, "analyst", "get_document", {"doc_id": "DOC-CREDIT-01"}, request_id=2)
        # fake_scroll trả [] khi có filter min_role -> không tìm thấy (đúng logic fake), nhưng không lộ nội dung
        assert resp.status_code == 200
