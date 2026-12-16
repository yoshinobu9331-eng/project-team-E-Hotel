"""Validation for headcount and reservation requests."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from app.schemas.common import (
    read_display_text,
    read_utc_datetime,
    require_object,
    unknown_field_errors,
    validation_error,
)

MIN_PARTY = 1
MAX_PARTY = 500


@dataclass(frozen=True)
class NewReservation:
    party_size: int
    reference_label: str | None
    reservation_time: datetime | None  # naive UTC


def _read_party_size(data: dict[str, Any], errors: dict[str, str]) -> int | None:
    value = data.get("party_size")
    if value is None:
        errors["party_size"] = "This field is required."
        return None
    # bool is a subclass of int in Python, so exclude it explicitly.
    if isinstance(value, bool) or not isinstance(value, int) or not MIN_PARTY <= value <= MAX_PARTY:
        errors["party_size"] = f"Must be a whole number between {MIN_PARTY} and {MAX_PARTY}."
        return None
    return value


def parse_party_size(payload: Any) -> int:
    """Validate a body that is exactly ``{"party_size": n}``."""
    data = require_object(payload)
    errors = unknown_field_errors(data, {"party_size"})
    party_size = _read_party_size(data, errors)
    if errors or party_size is None:
        raise validation_error(errors)
    return party_size


def parse_new_reservation(payload: Any, *, now: datetime) -> NewReservation:
    """Validate a new reservation: party size, optional short label and time.

    The label is for something like "Table 5". Do not put personal names in it.
    The time must carry a time zone and lie between yesterday and one year ahead.
    """
    data = require_object(payload)
    errors = unknown_field_errors(data, {"party_size", "reference_label", "reservation_time"})
    party_size = _read_party_size(data, errors)
    label = read_display_text(
        data, "reference_label", errors, min_length=0, max_length=50, required=False
    )
    reservation_time = read_utc_datetime(
        data,
        "reservation_time",
        errors,
        earliest=now - timedelta(days=1),
        latest=now + timedelta(days=366),
    )
    if errors or party_size is None:
        raise validation_error(errors)
    return NewReservation(
        party_size=party_size, reference_label=label, reservation_time=reservation_time
    )
