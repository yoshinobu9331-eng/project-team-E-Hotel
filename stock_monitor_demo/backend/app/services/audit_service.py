"""Writing audit log entries."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from app.repositories import audit_repo


def record(
    connection: Any,
    action: str,
    *,
    user_id: int | None = None,
    entity_type: str | None = None,
    entity_id: int | None = None,
    details: Mapping[str, Any] | None = None,
    ip_address: str | None = None,
) -> None:
    """Append an audit entry inside the caller's transaction.

    ``details`` must never contain passwords, tokens or other secrets, and
    should not contain what a user typed into a login form (a password can end
    up in the ID field by mistake).
    """
    details_json = json.dumps(dict(details), separators=(",", ":")) if details else None
    audit_repo.insert_audit_log(
        connection,
        user_id=user_id,
        action=action[:64],
        entity_type=entity_type,
        entity_id=entity_id,
        details_json=details_json,
        ip_address=ip_address[:45] if ip_address else None,
    )
