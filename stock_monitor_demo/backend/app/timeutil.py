"""Time helpers. The database stores every DATETIME in UTC."""

from __future__ import annotations

from datetime import datetime, timezone


def utcnow() -> datetime:
    """Current UTC time as a naive datetime, matching MySQL DATETIME values."""
    return datetime.now(timezone.utc).replace(tzinfo=None)
