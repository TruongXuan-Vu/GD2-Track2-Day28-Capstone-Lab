"""Ma trận quyền công cụ theo docs/API-SPEC.md.

Mỗi MCP server tự kiểm tra vai trò từ JWT (không tin agent-api/LiteLLM).
"""

from __future__ import annotations

KNOWN_ROLES = frozenset({"viewer", "analyst", "admin", "research"})

# docs/API-SPEC.md - Ma trận quyền công cụ
TOOL_ROLES: dict[str, frozenset[str]] = {
    "describe_dataset": frozenset({"viewer", "analyst", "admin", "research"}),
    "read_crm": frozenset({"viewer", "analyst", "admin"}),
    "read_erp": frozenset({"analyst", "admin"}),
    "query_gold": frozenset({"viewer", "analyst", "admin"}),
    "get_lineage": frozenset({"viewer", "analyst", "admin"}),
    "search_documents": frozenset({"viewer", "analyst", "admin", "research"}),
    "get_document": frozenset({"viewer", "analyst", "admin", "research"}),
    "create_credit_request": frozenset({"analyst", "admin"}),
}

# Tài liệu có min_role <= vai trò người gọi thì được thấy.
# viewer < analyst < admin; role `research` dùng riêng cho research-agent:
# được thấy tài liệu mức viewer + analyst (đủ để trả lời câu hỏi chính sách),
# không thấy tài liệu admin. Ghi rõ quyết định này trong docs/ của nhóm.
DOC_ROLE_ORDER = ("viewer", "analyst", "admin")
DOC_VISIBLE_ROLES: dict[str, tuple[str, ...]] = {
    "viewer": ("viewer",),
    "analyst": ("viewer", "analyst"),
    "admin": ("viewer", "analyst", "admin"),
    "research": ("viewer", "analyst"),
}


def role_allowed(tool: str, role: str) -> bool:
    """True nếu vai trò được gọi tool."""
    allowed = TOOL_ROLES.get(tool)
    if allowed is None:
        return False
    return role in allowed


def allowed_doc_roles(role: str) -> tuple[str, ...]:
    """Danh sách min_role được phép đọc với vai trò người gọi."""
    return DOC_VISIBLE_ROLES.get(role, ())
