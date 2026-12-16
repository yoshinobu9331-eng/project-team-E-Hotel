"""SQL for ``customer_state`` (the live headcount) and ``customer_events`` (its ledger)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class Counts:
    current_count: int
    expected_count: int
    updated_at: datetime | None


def _to_counts(row: dict[str, Any]) -> Counts:
    return Counts(
        current_count=int(row["current_count"]),
        expected_count=int(row["expected_count"]),
        updated_at=row["updated_at"],
    )


def get_counts(connection: Any) -> Counts:
    """Read the live counts (the single row with id 1)."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT current_count, expected_count, updated_at FROM customer_state WHERE id = 1"
        )
        row = cursor.fetchone()
    return _to_counts(row)


def get_counts_for_update(connection: Any) -> Counts:
    """Read the live counts and lock the row until the transaction ends.

    Every headcount change takes this lock first, so simultaneous changes run
    one after the other and the counts can never be corrupted.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT current_count, expected_count, updated_at "
            "FROM customer_state WHERE id = 1 FOR UPDATE"
        )
        row = cursor.fetchone()
    return _to_counts(row)


def set_counts(connection: Any, current_count: int, expected_count: int) -> None:
    """Store the new counts."""
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE customer_state SET current_count = %s, expected_count = %s WHERE id = 1",
            (current_count, expected_count),
        )


def insert_event(
    connection: Any,
    *,
    event_type: str,
    party_size: int,
    reservation_id: int | None,
    current_after: int,
    expected_after: int,
    created_by: int,
    created_at: datetime,
) -> int:
    """Append one headcount change to the ledger. Events are never updated or deleted."""
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO customer_events (event_type, party_size, reservation_id, "
            "current_after, expected_after, created_by, created_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (
                event_type,
                party_size,
                reservation_id,
                current_after,
                expected_after,
                created_by,
                created_at,
            ),
        )
        return int(cursor.lastrowid)
