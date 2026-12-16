"""SQL for the append-only ``waste_records`` table (food loss)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any


def insert_record(
    connection: Any,
    *,
    food_id: int,
    leftover_weight_g: Decimal,
    discarded_weight_g: Decimal,
    reason: str,
    note: str | None,
    recorded_by: int,
    recorded_at: datetime,
) -> int:
    """Append one record and return its ID. Records are never updated or deleted."""
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO waste_records (food_id, leftover_weight_g, discarded_weight_g, "
            "reason, note, recorded_by, recorded_at) VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (
                food_id,
                leftover_weight_g,
                discarded_weight_g,
                reason,
                note,
                recorded_by,
                recorded_at,
            ),
        )
        return int(cursor.lastrowid)
