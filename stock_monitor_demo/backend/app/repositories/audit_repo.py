"""SQL for the append-only ``audit_logs`` table."""

from __future__ import annotations

from typing import Any


def insert_audit_log(
    connection: Any,
    *,
    user_id: int | None,
    action: str,
    entity_type: str | None,
    entity_id: int | None,
    details_json: str | None,
    ip_address: str | None,
) -> None:
    """Append one audit row. Audit rows are never updated or deleted."""
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO audit_logs "
            "(user_id, action, entity_type, entity_id, details, ip_address) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (user_id, action, entity_type, entity_id, details_json, ip_address),
        )
