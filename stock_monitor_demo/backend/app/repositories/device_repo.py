"""SQL for the ``devices`` table. Parameterized statements only."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

import pymysql

_DUPLICATE_ENTRY = 1062


class DuplicateDeviceError(Exception):
    """A device with this code (or token) already exists."""


@dataclass(frozen=True)
class DeviceRecord:
    """A row of ``devices``. ``token_hash`` must never leave the server."""

    id: int
    device_code: str
    token_hash: str
    tray_tare_g: Decimal
    max_weight_g: Decimal
    food_id: int | None
    is_active: bool
    last_sequence: int


def _to_record(row: dict[str, Any]) -> DeviceRecord:
    return DeviceRecord(
        id=int(row["id"]),
        device_code=row["device_code"],
        token_hash=row["token_hash"],
        tray_tare_g=Decimal(row["tray_tare_g"]),
        max_weight_g=Decimal(row["max_weight_g"]),
        food_id=int(row["food_id"]) if row["food_id"] is not None else None,
        is_active=bool(row["is_active"]),
        last_sequence=int(row["last_sequence"]),
    )


def get_by_code(connection: Any, device_code: str) -> DeviceRecord | None:
    """Fetch a device by its code."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT id, device_code, token_hash, tray_tare_g, max_weight_g, "
            "food_id, is_active, last_sequence "
            "FROM devices WHERE device_code = %s",
            (device_code,),
        )
        row = cursor.fetchone()
    return _to_record(row) if row else None


def get_active_by_food_id(connection: Any, food_id: int) -> DeviceRecord | None:
    """The active device whose tray currently holds this dish, if any."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT id, device_code, token_hash, tray_tare_g, max_weight_g, "
            "food_id, is_active, last_sequence "
            "FROM devices WHERE food_id = %s AND is_active = 1 ORDER BY id LIMIT 1",
            (food_id,),
        )
        row = cursor.fetchone()
    return _to_record(row) if row else None


def assign_food(connection: Any, device_id: int, food_id: int) -> bool:
    """Put a dish on a device's tray, only if the tray is currently free.

    One conditional UPDATE both checks and assigns, so two simultaneous requests
    cannot both claim the same tray. Returns False if the tray is taken or the
    device is inactive.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE devices SET food_id = %s "
            "WHERE id = %s AND is_active = 1 AND food_id IS NULL",
            (food_id, device_id),
        )
        return cursor.rowcount == 1


def clear_food(connection: Any, food_id: int) -> None:
    """Free every tray that held this dish (used when the dish is deleted)."""
    with connection.cursor() as cursor:
        cursor.execute("UPDATE devices SET food_id = NULL WHERE food_id = %s", (food_id,))


def claim_sequence(
    connection: Any, device_id: int, sequence: int, now: datetime
) -> bool:
    """Atomically accept ``sequence`` only if it is higher than every earlier one.

    One UPDATE both checks and records the number, so two simultaneous requests
    with the same sequence cannot both succeed, and no explicit lock is needed.
    Returns False for a duplicate, a replay of an older number, or an inactive
    device. If the surrounding transaction later rolls back, the claim does too.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE devices SET last_sequence = %s, last_seen_at = %s "
            "WHERE id = %s AND is_active = 1 AND last_sequence < %s",
            (sequence, now, device_id, sequence),
        )
        return cursor.rowcount == 1


def create_device(
    connection: Any,
    device_code: str,
    token_hash: str,
    max_weight_g: Decimal,
    tray_tare_g: Decimal,
) -> int:
    """Insert a device and return its ID.

    Raises:
        DuplicateDeviceError: the device code already exists.
    """
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO devices (device_code, token_hash, max_weight_g, tray_tare_g) "
                "VALUES (%s, %s, %s, %s)",
                (device_code, token_hash, max_weight_g, tray_tare_g),
            )
            return int(cursor.lastrowid)
    except pymysql.err.IntegrityError as exc:
        if exc.args and exc.args[0] == _DUPLICATE_ENTRY:
            raise DuplicateDeviceError from exc
        raise


def replace_token(connection: Any, device_code: str, token_hash: str) -> bool:
    """Store a new token hash and restart the sequence counter at 0.

    Restarting is safe: every captured old message carries the OLD token, which
    no longer works. Returns False when no such device exists.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE devices SET token_hash = %s, last_sequence = 0 WHERE device_code = %s",
            (token_hash, device_code),
        )
        return cursor.rowcount == 1
