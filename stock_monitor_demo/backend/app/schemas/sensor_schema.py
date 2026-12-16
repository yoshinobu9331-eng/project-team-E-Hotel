"""Validation for a measurement sent by the Raspberry Pi.

Never trust the hardware: every field is checked for type, range and format.
Python's JSON parser accepts the non-standard values NaN and Infinity, so the
weight is explicitly required to be finite.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.schemas.common import require_object, unknown_field_errors, validation_error

MAX_SEQUENCE = 2**53 - 1
HARD_MAX_WEIGHT_G = 100_000  # absolute ceiling; each device also has its own, lower, maximum
_CENT = Decimal("0.01")
_ALLOWED_FIELDS = {"sequence", "measured_at", "gross_weight_g", "heartbeat"}


@dataclass(frozen=True)
class SensorReading:
    sequence: int
    measured_at: datetime  # naive UTC
    gross_weight_g: Decimal  # tray + food, rounded to 0.01 g
    is_heartbeat: bool


def _read_sequence(data: dict[str, Any], errors: dict[str, str]) -> int | None:
    value = data.get("sequence")
    if value is None:
        errors["sequence"] = "This field is required."
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_SEQUENCE:
        errors["sequence"] = f"Must be a whole number between 1 and {MAX_SEQUENCE}."
        return None
    return value


def _read_weight(data: dict[str, Any], errors: dict[str, str]) -> Decimal | None:
    value = data.get("gross_weight_g")
    if value is None:
        errors["gross_weight_g"] = "This field is required."
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        errors["gross_weight_g"] = "Must be a number."
        return None
    if isinstance(value, float) and not math.isfinite(value):
        errors["gross_weight_g"] = "Must be a finite number."
        return None
    if not 0 <= value <= HARD_MAX_WEIGHT_G:
        errors["gross_weight_g"] = f"Must be between 0 and {HARD_MAX_WEIGHT_G} grams."
        return None
    return Decimal(str(value)).quantize(_CENT, ROUND_HALF_UP)


def _read_time(
    data: dict[str, Any],
    errors: dict[str, str],
    *,
    now: datetime,
    max_future: timedelta,
    max_age: timedelta,
) -> datetime | None:
    value = data.get("measured_at")
    if value is None:
        errors["measured_at"] = "This field is required."
        return None
    example = "Must be an ISO 8601 time with a time zone, for example 2026-11-29T12:00:00Z."
    if not isinstance(value, str) or len(value) > 40:
        errors["measured_at"] = example
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        errors["measured_at"] = example
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        errors["measured_at"] = example
        return None
    try:
        utc_time = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    except (OverflowError, ValueError):
        errors["measured_at"] = example
        return None
    if utc_time > now + max_future:
        errors["measured_at"] = "Must not be in the future."
        return None
    if utc_time < now - max_age:
        errors["measured_at"] = "Is too old."
        return None
    return utc_time


def parse_sensor_reading(
    payload: Any,
    *,
    now: datetime,
    max_future: timedelta,
    max_age: timedelta,
) -> SensorReading:
    """Validate a sensor body. Raises ``ApiError`` (HTTP 400) when anything is wrong.

    Args:
        now: Current UTC time (naive).
        max_future: How far ahead of ``now`` a timestamp may be (clock drift).
        max_age: How old a timestamp may be (readings queued during an outage).
    """
    data = require_object(payload)
    errors = unknown_field_errors(data, _ALLOWED_FIELDS)

    sequence = _read_sequence(data, errors)
    weight = _read_weight(data, errors)
    measured_at = _read_time(data, errors, now=now, max_future=max_future, max_age=max_age)

    heartbeat = data.get("heartbeat", False)
    if not isinstance(heartbeat, bool):
        errors["heartbeat"] = "Must be true or false."

    if errors or sequence is None or weight is None or measured_at is None:
        raise validation_error(errors)
    return SensorReading(
        sequence=sequence,
        measured_at=measured_at,
        gross_weight_g=weight,
        is_heartbeat=heartbeat,
    )
