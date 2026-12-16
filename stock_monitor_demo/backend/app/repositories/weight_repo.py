"""SQL for the append-only ``weight_records`` table."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

import pymysql

_DUPLICATE_ENTRY = 1062


class DuplicateSequenceError(Exception):
    """This device already has a record with this sequence number."""


@dataclass(frozen=True)
class LatestReading:
    net_weight_g: Decimal
    received_at: datetime


def insert_weight_record(
    connection: Any,
    *,
    device_id: int,
    food_id: int | None,
    sequence_number: int,
    gross_weight_g: Decimal,
    net_weight_g: Decimal | None,
    remaining_percent: Decimal | None,
    is_heartbeat: bool,
    measured_at: datetime,
    received_at: datetime,
) -> int:
    """Append one measurement and return its ID. Records are never updated.

    Raises:
        DuplicateSequenceError: the database's unique (device, sequence) rule
            fired, the last line of defence against a replay.
    """
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO weight_records "
                "(device_id, food_id, sequence_number, gross_weight_g, net_weight_g, "
                "remaining_percent, is_heartbeat, measured_at, received_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    device_id,
                    food_id,
                    sequence_number,
                    gross_weight_g,
                    net_weight_g,
                    remaining_percent,
                    1 if is_heartbeat else 0,
                    measured_at,
                    received_at,
                ),
            )
            return int(cursor.lastrowid)
    except pymysql.err.IntegrityError as exc:
        if exc.args and exc.args[0] == _DUPLICATE_ENTRY:
            raise DuplicateSequenceError from exc
        raise


def get_latest_for_food(connection: Any, food_id: int) -> LatestReading | None:
    """The newest measurement that has a food weight, or None if there is none."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT net_weight_g, received_at FROM weight_records "
            "WHERE food_id = %s AND net_weight_g IS NOT NULL "
            "ORDER BY measured_at DESC, id DESC LIMIT 1",
            (food_id,),
        )
        row = cursor.fetchone()
    if not row:
        return None
    return LatestReading(
        net_weight_g=Decimal(row["net_weight_g"]), received_at=row["received_at"]
    )


def get_min_net_since(connection: Any, food_id: int, since: datetime) -> Decimal | None:
    """The lowest food weight measured at or after ``since``, or None if none."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT MIN(net_weight_g) AS lowest FROM weight_records "
            "WHERE food_id = %s AND measured_at >= %s AND net_weight_g IS NOT NULL",
            (food_id, since),
        )
        row = cursor.fetchone()
    if not row or row["lowest"] is None:
        return None
    return Decimal(row["lowest"])
