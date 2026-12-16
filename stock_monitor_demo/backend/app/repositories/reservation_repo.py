"""SQL for the ``reservations`` table."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class ReservationRecord:
    id: int
    party_size: int
    reference_label: str | None
    reservation_time: datetime | None
    status: str


def _to_record(row: dict[str, Any]) -> ReservationRecord:
    return ReservationRecord(
        id=int(row["id"]),
        party_size=int(row["party_size"]),
        reference_label=row["reference_label"],
        reservation_time=row["reservation_time"],
        status=row["status"],
    )


def create(
    connection: Any,
    *,
    party_size: int,
    reference_label: str | None,
    reservation_time: datetime | None,
    created_by: int,
) -> int:
    """Insert a confirmed reservation and return its ID."""
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO reservations (party_size, reference_label, reservation_time, "
            "status, created_by) VALUES (%s, %s, %s, 'confirmed', %s)",
            (party_size, reference_label, reservation_time, created_by),
        )
        return int(cursor.lastrowid)


def get_for_update(connection: Any, reservation_id: int) -> ReservationRecord | None:
    """Fetch a reservation and lock it, so it can only be cancelled or checked in once."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT id, party_size, reference_label, reservation_time, status "
            "FROM reservations WHERE id = %s FOR UPDATE",
            (reservation_id,),
        )
        row = cursor.fetchone()
    return _to_record(row) if row else None


def set_status(connection: Any, reservation_id: int, status: str) -> None:
    """Move a reservation to ``cancelled`` or ``checked_in``."""
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE reservations SET status = %s WHERE id = %s",
            (status, reservation_id),
        )


def list_confirmed(connection: Any, limit: int) -> list[ReservationRecord]:
    """Reservations still waiting to arrive: soonest first, no-time ones last."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT id, party_size, reference_label, reservation_time, status "
            "FROM reservations WHERE status = 'confirmed' "
            "ORDER BY reservation_time IS NULL, reservation_time, id LIMIT %s",
            (limit,),
        )
        rows = cursor.fetchall()
    return [_to_record(row) for row in rows]
