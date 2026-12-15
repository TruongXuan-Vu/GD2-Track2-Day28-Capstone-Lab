from __future__ import annotations

import pytest

from common.rbac import TOOL_ROLES, allowed_doc_roles, role_allowed


EXPECTED = {
    "describe_dataset": {"viewer", "analyst", "admin", "research"},
    "read_crm": {"viewer", "analyst", "admin"},
    "read_erp": {"analyst", "admin"},
    "query_gold": {"viewer", "analyst", "admin"},
    "get_lineage": {"viewer", "analyst", "admin"},
    "search_documents": {"viewer", "analyst", "admin", "research"},
    "get_document": {"viewer", "analyst", "admin", "research"},
    "create_credit_request": {"analyst", "admin"},
}


def test_tool_matrix_matches_spec():
    assert {k: set(v) for k, v in TOOL_ROLES.items()} == EXPECTED


@pytest.mark.parametrize(
    "tool,role,expected",
    [
        ("read_crm", "viewer", True),
        ("read_erp", "viewer", False),
        ("read_erp", "analyst", True),
        ("read_erp", "admin", True),
        ("read_erp", "research", False),
        ("query_gold", "viewer", True),
        ("query_gold", "research", False),
        ("search_documents", "viewer", True),
        ("search_documents", "research", True),
        ("create_credit_request", "viewer", False),
        ("create_credit_request", "analyst", True),
        ("create_credit_request", "admin", True),
        ("create_credit_request", "research", False),
        ("unknown_tool", "admin", False),
    ],
)
def test_role_allowed(tool, role, expected):
    assert role_allowed(tool, role) is expected


def test_doc_visibility_by_role():
    assert allowed_doc_roles("viewer") == ("viewer",)
    assert allowed_doc_roles("analyst") == ("viewer", "analyst")
    assert allowed_doc_roles("admin") == ("viewer", "analyst", "admin")
    assert allowed_doc_roles("research") == ("viewer", "analyst")
    assert allowed_doc_roles("unknown") == ()
