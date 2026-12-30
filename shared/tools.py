"""Allowlisted read-only tools (LLM may propose only these; never write tools)."""
from __future__ import annotations

from pathlib import Path

from provider.db import get_inventory
from shared.db import connect_app_db

ALLOWED_READ_TOOLS = frozenset({"lookup_product_catalogue", "check_seat_inventory"})


class ToolNotAllowedError(PermissionError):
    """Raised when an unknown or write tool is requested."""


def run_read_tool(
    tool_name: str,
    *,
    app_db_path: Path,
    provider_db_path: Path,
    product_id: str | None = None,
) -> dict[str, object]:
    """Execute an allowlisted read-only tool; reject everything else."""
    if tool_name not in ALLOWED_READ_TOOLS:
        raise ToolNotAllowedError(f"Tool '{tool_name}' is not in the read-only allowlist.")

    if tool_name == "lookup_product_catalogue":
        conn = connect_app_db(app_db_path)
        try:
            rows = conn.execute(
                "SELECT product_id, name, category, policy_code, is_paid FROM products ORDER BY product_id"
            ).fetchall()
            return {"tool": tool_name, "products": [dict(r) for r in rows]}
        finally:
            conn.close()

    pid = product_id or "prod_editor"
    seats = get_inventory(provider_db_path, pid)
    return {"tool": tool_name, "product_id": pid, "seats_available": seats}

