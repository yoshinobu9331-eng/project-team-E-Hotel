"""Validation of "record food loss" (leftover and discarded food)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.schemas.common import (
    HARD_MAX_WEIGHT_G,
    read_decimal,
    read_display_text,
    require_object,
    unknown_field_errors,
    validation_error,
)

WASTE_REASONS = ("end_of_service", "expired", "spoiled", "other")
_MAX_FOOD_ID = 9_223_372_036_854_775_807
_ALLOWED = {"food_id", "leftover_weight_g", "discarded_weight_g", "reason", "note"}


@dataclass(frozen=True)
class NewWaste:
    food_id: int
    leftover_weight_g: Decimal
    discarded_weight_g: Decimal
    reason: str
    note: str | None


def parse_new_waste(payload: Any) -> NewWaste:
    """Body: ``food_id``, ``leftover_weight_g`` (> 0), ``discarded_weight_g`` (0..leftover).

    Optional: ``reason`` (default ``end_of_service``) and ``note``.
    """
    data = require_object(payload)
    errors = unknown_field_errors(data, _ALLOWED)

    food_id = data.get("food_id")
    if food_id is None:
        errors["food_id"] = "This field is required."
    elif isinstance(food_id, bool) or not isinstance(food_id, int) or not 1 <= food_id <= _MAX_FOOD_ID:
        errors["food_id"] = "Must be a whole number of a dish."
        food_id = None

    leftover = read_decimal(data, "leftover_weight_g", errors, low=0, high=HARD_MAX_WEIGHT_G)
    discarded = read_decimal(
        data, "discarded_weight_g", errors, low=0, high=HARD_MAX_WEIGHT_G, low_inclusive=True
    )
    if leftover is not None and discarded is not None and discarded > leftover:
        errors["discarded_weight_g"] = "Must not be more than the leftover weight."

    reason = data.get("reason", "end_of_service")
    if not isinstance(reason, str) or reason not in WASTE_REASONS:
        errors["reason"] = "Must be one of: " + ", ".join(WASTE_REASONS) + "."
        reason = "end_of_service"

    note = read_display_text(data, "note", errors, min_length=0, max_length=255, required=False)

    if errors:
        raise validation_error(errors)
    assert food_id is not None and leftover is not None and discarded is not None
    return NewWaste(
        food_id=food_id,
        leftover_weight_g=leftover,
        discarded_weight_g=discarded,
        reason=reason,
        note=note,
    )
