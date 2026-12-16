"""SQL for the ``foods`` table. Parameterized statements only.

Foods are never deleted from the database: "delete" sets ``deleted_at`` so the
weight, refill and waste history that refers to a dish stays intact.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

import pymysql

_DUPLICATE_ENTRY = 1062


class DuplicateFoodNameError(Exception):
    """An active dish with this name already exists."""


@dataclass(frozen=True)
class FoodRecord:
    """The columns the sensor and refill paths need."""

    id: int
    name: str
    current_baseline_g: Decimal


@dataclass(frozen=True)
class FoodView:
    """A dish with its tray device and its most recent measurement (one query)."""

    id: int
    name: str
    current_baseline_g: Decimal
    low_threshold_percent: Decimal
    refill_threshold_percent: Decimal
    device_code: str | None
    tray_tare_g: Decimal | None
    max_weight_g: Decimal | None
    last_seen_at: datetime | None
    latest_net_weight_g: Decimal | None
    latest_measured_at: datetime | None
    latest_received_at: datetime | None


def _decimal_or_none(value: Any) -> Decimal | None:
    return Decimal(value) if value is not None else None


def _to_view(row: dict[str, Any]) -> FoodView:
    return FoodView(
        id=int(row["id"]),
        name=row["name"],
        current_baseline_g=Decimal(row["current_baseline_g"]),
        low_threshold_percent=Decimal(row["low_threshold_percent"]),
        refill_threshold_percent=Decimal(row["refill_threshold_percent"]),
        device_code=row["device_code"],
        tray_tare_g=_decimal_or_none(row["tray_tare_g"]),
        max_weight_g=_decimal_or_none(row["max_weight_g"]),
        last_seen_at=row["last_seen_at"],
        latest_net_weight_g=_decimal_or_none(row["net_weight_g"]),
        latest_measured_at=row["measured_at"],
        latest_received_at=row["received_at"],
    )


# Fixed text only; the dish ID is always passed as a parameter. Each dish is
# joined to its active device and to its newest measurement.
_VIEW_SQL = (
    "SELECT f.id, f.name, f.current_baseline_g, f.low_threshold_percent, "
    "f.refill_threshold_percent, d.device_code, d.tray_tare_g, d.max_weight_g, "
    "d.last_seen_at, w.net_weight_g, w.measured_at, w.received_at "
    "FROM foods f "
    "LEFT JOIN devices d ON d.food_id = f.id AND d.is_active = 1 "
    "LEFT JOIN weight_records w ON w.id = ("
    "SELECT w2.id FROM weight_records w2 WHERE w2.food_id = f.id "
    "ORDER BY w2.measured_at DESC, w2.id DESC LIMIT 1) "
    "WHERE f.deleted_at IS NULL"
)


def list_active_views(connection: Any) -> list[FoodView]:
    """All dishes that have not been deleted, in name order."""
    with connection.cursor() as cursor:
        cursor.execute(_VIEW_SQL + " ORDER BY f.name, f.id")
        rows = cursor.fetchall()
    return [_to_view(row) for row in rows]


def get_active_view(connection: Any, food_id: int) -> FoodView | None:
    """One dish with its device and latest measurement, or None if deleted/unknown."""
    with connection.cursor() as cursor:
        cursor.execute(_VIEW_SQL + " AND f.id = %s", (food_id,))
        row = cursor.fetchone()
    return _to_view(row) if row else None


def get_active_by_id(connection: Any, food_id: int) -> FoodRecord | None:
    """Fetch a dish that has not been deleted. Deleted dishes return None."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT id, name, current_baseline_g "
            "FROM foods WHERE id = %s AND deleted_at IS NULL",
            (food_id,),
        )
        row = cursor.fetchone()
    return _to_record(row)


def get_active_for_update(connection: Any, food_id: int) -> FoodRecord | None:
    """Like ``get_active_by_id`` but locks the row until the transaction ends.

    Used before changing a dish, so two staff members cannot refill or delete
    the same dish at the same moment.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT id, name, current_baseline_g "
            "FROM foods WHERE id = %s AND deleted_at IS NULL FOR UPDATE",
            (food_id,),
        )
        row = cursor.fetchone()
    return _to_record(row)


def _to_record(row: dict[str, Any] | None) -> FoodRecord | None:
    if not row:
        return None
    return FoodRecord(
        id=int(row["id"]),
        name=row["name"],
        current_baseline_g=Decimal(row["current_baseline_g"]),
    )


def insert_food(
    connection: Any,
    *,
    name: str,
    baseline_g: Decimal,
    low_threshold_percent: Decimal,
    refill_threshold_percent: Decimal,
    created_by: int,
) -> int:
    """Insert a dish and return its ID.

    Raises:
        DuplicateFoodNameError: an active dish already has this name (the
            database's unique rule on active names fired).
    """
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO foods (name, current_baseline_g, low_threshold_percent, "
                "refill_threshold_percent, created_by) VALUES (%s, %s, %s, %s, %s)",
                (name, baseline_g, low_threshold_percent, refill_threshold_percent, created_by),
            )
            return int(cursor.lastrowid)
    except pymysql.err.IntegrityError as exc:
        if exc.args and exc.args[0] == _DUPLICATE_ENTRY:
            raise DuplicateFoodNameError from exc
        raise


def update_baseline(connection: Any, food_id: int, baseline_g: Decimal) -> None:
    """Set the weight that counts as 100% from now on."""
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE foods SET current_baseline_g = %s WHERE id = %s AND deleted_at IS NULL",
            (baseline_g, food_id),
        )


def soft_delete(connection: Any, food_id: int, user_id: int, now: datetime) -> None:
    """Hide a dish. Its history stays in the database."""
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE foods SET deleted_at = %s, deleted_by = %s "
            "WHERE id = %s AND deleted_at IS NULL",
            (now, user_id, food_id),
        )


def get_thresholds(connection: Any, food_id: int) -> tuple[Decimal, Decimal] | None:
    """(low %, refill %) of an active dish. Call after ``get_active_for_update``."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT low_threshold_percent, refill_threshold_percent "
            "FROM foods WHERE id = %s AND deleted_at IS NULL",
            (food_id,),
        )
        row = cursor.fetchone()
    if not row:
        return None
    return Decimal(row["low_threshold_percent"]), Decimal(row["refill_threshold_percent"])


def update_details(
    connection: Any,
    food_id: int,
    *,
    name: str,
    low_threshold_percent: Decimal,
    refill_threshold_percent: Decimal,
) -> None:
    """Set the name and alert levels of an active dish.

    Raises:
        DuplicateFoodNameError: another active dish already has this name.
    """
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE foods SET name = %s, low_threshold_percent = %s, "
                "refill_threshold_percent = %s WHERE id = %s AND deleted_at IS NULL",
                (name, low_threshold_percent, refill_threshold_percent, food_id),
            )
    except pymysql.err.IntegrityError as exc:
        if exc.args and exc.args[0] == _DUPLICATE_ENTRY:
            raise DuplicateFoodNameError from exc
        raise
