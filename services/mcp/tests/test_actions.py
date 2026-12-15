from __future__ import annotations

import os
import re

import pytest

from mcp_actions.app import request_id_from_key


def test_request_id_deterministic_and_numeric():
    rid = request_id_from_key("credit-C-1001-2000000000")
    assert re.fullmatch(r"R-\d+", rid)
    assert request_id_from_key("credit-C-1001-2000000000") == rid
    assert request_id_from_key("credit-C-1001-2000000001") != rid


def test_create_request_sync_idempotent_with_postgres(monkeypatch):
    """Integration test: cần TEST_MCP_PG_DSN trỏ tới Postgres có schema crm/erp."""
    dsn = os.environ.get("TEST_MCP_PG_DSN")
    if not dsn:
        pytest.skip("Không có TEST_MCP_PG_DSN, bỏ qua integration test Postgres")
    monkeypatch.setenv("MCP_DB_DSN", dsn)
    import psycopg
    from mcp_actions.app import create_request_sync

    account_id = "C-9999"
    key = "pytest-key-0001"
    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM erp.credit_requests WHERE idempotency_key = %s", (key,))
            cur.execute("DELETE FROM crm.accounts WHERE id = %s", (account_id,))
            cur.execute(
                "INSERT INTO crm.accounts (id, display_name, region, segment, status, credit_vnd, updated_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, now())",
                (account_id, "Test Co", "Miền Bắc", "sme", "active", 100_000_000),
            )
        conn.commit()

    first = create_request_sync(account_id, 50_000_000, "test reason", key)
    second = create_request_sync(account_id, 50_000_000, "test reason", key)
    assert first["created"] is True and first["idempotent_replay"] is False
    assert second["created"] is False and second["idempotent_replay"] is True
    assert first["request_id"] == second["request_id"]
    assert first["status"] == "submitted"

    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM erp.credit_requests WHERE idempotency_key = %s", (key,))
            assert cur.fetchone()[0] == 1
            cur.execute("DELETE FROM erp.credit_requests WHERE idempotency_key = %s", (key,))
            cur.execute("DELETE FROM crm.accounts WHERE id = %s", (account_id,))
        conn.commit()

    with pytest.raises(ValueError):
        create_request_sync("C-0000-missing", 1_000, "x", "pytest-key-0002")
