from __future__ import annotations

import pytest

from mcp_knowledge.app import embed_text, qdrant_search, role_filter


def test_role_filter_contains_role_constraint_in_query():
    f = role_filter("viewer")
    assert f == {"must": [{"key": "min_role", "match": {"any": ["viewer"]}}]}

    f = role_filter("analyst")
    assert f["must"][0]["match"]["any"] == ["viewer", "analyst"]

    f = role_filter("admin")
    assert set(f["must"][0]["match"]["any"]) == {"viewer", "analyst", "admin"}

    f = role_filter("research")
    assert set(f["must"][0]["match"]["any"]) == {"viewer", "analyst"}


def test_role_filter_with_category():
    f = role_filter("analyst", "credit")
    assert {"key": "category", "match": {"value": "credit"}} in f["must"]
    assert len(f["must"]) == 2


def test_role_filter_unknown_role_denied():
    with pytest.raises(PermissionError):
        role_filter("unknown")


class _FakeResponse:
    def __init__(self, status_code: int, payload):
        self.status_code = status_code
        self._payload = payload
        self.text = str(payload)

    def json(self):
        return self._payload


class _FakeClient:
    calls: list[dict] = []
    response_payload: dict = {}

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def post(self, url, headers=None, json=None):
        _FakeClient.calls.append({"url": url, "headers": headers, "json": json})
        return _FakeResponse(200, _FakeClient.response_payload)


@pytest.mark.asyncio
async def test_embed_text_checks_dimension(monkeypatch):
    monkeypatch.setenv("LITELLM_API_KEY", "test-key")
    monkeypatch.setenv("LITELLM_URL", "http://litellm:4000")
    monkeypatch.setattr("mcp_knowledge.app.httpx.AsyncClient", _FakeClient)
    _FakeClient.calls = []
    _FakeClient.response_payload = {"data": [{"embedding": [0.1] * 384}]}

    vector = await embed_text("hạn mức tín dụng")
    assert len(vector) == 384
    call = _FakeClient.calls[0]
    assert call["url"] == "http://litellm:4000/v1/embeddings"
    assert call["json"] == {"model": "embed", "input": ["hạn mức tín dụng"]}
    assert call["headers"]["Authorization"] == "Bearer test-key"


@pytest.mark.asyncio
async def test_embed_text_rejects_wrong_dimension(monkeypatch):
    monkeypatch.setenv("LITELLM_API_KEY", "test-key")
    monkeypatch.setattr("mcp_knowledge.app.httpx.AsyncClient", _FakeClient)
    _FakeClient.calls = []
    _FakeClient.response_payload = {"data": [{"embedding": [0.1] * 10}]}
    with pytest.raises(RuntimeError):
        await embed_text("x")


@pytest.mark.asyncio
async def test_qdrant_search_sends_filter_in_query(monkeypatch):
    monkeypatch.setenv("QDRANT_API_KEY", "qdrant-key")
    monkeypatch.setenv("QDRANT_URL", "http://qdrant:6333")
    monkeypatch.setattr("mcp_knowledge.app.httpx.AsyncClient", _FakeClient)
    _FakeClient.calls = []
    _FakeClient.response_payload = {"result": [{"id": 1, "score": 0.9, "payload": {"doc_id": "DOC-CREDIT-01"}}]}

    f = role_filter("viewer")
    points = await qdrant_search([0.0] * 384, limit=3, filter_=f)
    assert len(points) == 1
    call = _FakeClient.calls[0]
    assert call["url"] == "http://qdrant:6333/collections/docs/points/search"
    assert call["json"]["filter"] == f
    assert call["headers"]["api-key"] == "qdrant-key"
