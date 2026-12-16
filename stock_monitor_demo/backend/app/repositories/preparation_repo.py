"""SQL for the append-only ``preparation_records`` table (first preparation and refills)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any


@dataclass(frozen=True)
class PreparationRow:
    id: int
    record_type: str
    amount_g: Decimal
    weight_before_g: Decimal | None
    baseline_weight_g: Decimal
    note: str | None
    recorded_by: str
    recorded_at: datetime


def insert_record(
    connection: Any,
    *,
    food_id: int,
    record_type: str,
    amount_g: Decimal,
    weight_before_g: Decimal | None,
    baseline_weight_g: Decimal,
    note: str | None,
    recorded_by: int,
    recorded_at: datetime,
) -> int:
    """Append one record and return its ID. Records are never updated or deleted."""
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO preparation_records (food_id, record_type, amount_g, "
            "weight_before_g, baseline_weight_g, note, recorded_by, recorded_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (
                food_id,
                record_type,
                amount_g,
                weight_before_g,
                baseline_weight_g,
                note,
                recorded_by,
                recorded_at,
            ),
        )
        return int(cursor.lastrowid)


def get_last_recorded_at(connection: Any, food_id: int) -> datetime | None:
    """When this dish was last prepared or refilled, or None if never."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT MAX(recorded_at) AS last_at FROM preparation_records WHERE food_id = %s",
            (food_id,),
        )
        row = cursor.fetchone()
    return row["last_at"] if row else None


def list_for_food(
    connection: Any, food_id: int, limit: int, offset: int
) -> list[PreparationRow]:
    """Newest first. ``limit`` and ``offset`` are validated integers, sent as parameters."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT p.id, p.record_type, p.amount_g, p.weight_before_g, "
            "p.baseline_weight_g, p.note, p.recorded_at, u.login_id "
            "FROM preparation_records p JOIN users u ON u.id = p.recorded_by "
            "WHERE p.food_id = %s "
            "ORDER BY p.recorded_at DESC, p.id DESC LIMIT %s OFFSET %s",
            (food_id, limit, offset),
        )
        rows = cursor.fetchall()
    return [
        PreparationRow(
            id=int(row["id"]),
            record_type=row["record_type"],
            amount_g=Decimal(row["amount_g"]),
            weight_before_g=(
                Decimal(row["weight_before_g"]) if row["weight_before_g"] is not None else None
            ),
            baseline_weight_g=Decimal(row["baseline_weight_g"]),
            note=row["note"],
            recorded_by=row["login_id"],
            recorded_at=row["recorded_at"],
        )
        for row in rows
    ]
