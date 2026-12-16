"""Validation for dish and refill requests."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.schemas.common import (
    read_decimal,
    read_display_text,
    read_grams,
    require_object,
    unknown_field_errors,
    validation_error,
)
from app.security.device_tokens import DEVICE_CODE_PATTERN

DEFAULT_LOW_PERCENT = Decimal("50.00")
DEFAULT_REFILL_PERCENT = Decimal("30.00")


@dataclass(frozen=True)
class NewFood:
    name: str
    baseline_weight_g: Decimal
    device_code: str | None
    low_threshold_percent: Decimal
    refill_threshold_percent: Decimal


@dataclass(frozen=True)
class FoodUpdate:
    """Fields to change; ``None`` means "leave as it is"."""

    name: str | None
    low_threshold_percent: Decimal | None
    refill_threshold_percent: Decimal | None


@dataclass(frozen=True)
class RefillRequest:
    baseline_weight_g: Decimal  # the chef's new 100%
    amount_g: Decimal | None  # None = work it out from the sensor
    note: str | None


def parse_new_food(payload: Any) -> NewFood:
    """Validate "add a dish": a name and the first weight (the 100%).

    ``device_code`` (the tray) and the two percent thresholds are optional; the
    thresholds default to Low at 50% and Refill Required at 30%.
    """
    data = require_object(payload)
    errors = unknown_field_errors(
        data,
        {
            "name",
            "baseline_weight_g",
            "device_code",
            "low_threshold_percent",
            "refill_threshold_percent",
        },
    )
    name = read_display_text(data, "name", errors, min_length=1, max_length=100)
    baseline = read_grams(data, "baseline_weight_g", errors)

    device_code = data.get("device_code")
    if device_code is not None and not (
        isinstance(device_code, str) and DEVICE_CODE_PATTERN.fullmatch(device_code)
    ):
        errors["device_code"] = "Must be a device code such as tray-pi-01."
        device_code = None

    low = read_decimal(
        data, "low_threshold_percent", errors, low=0, high=100, required=False
    )
    refill = read_decimal(
        data, "refill_threshold_percent", errors, low=0, high=100, required=False
    )
    low = low if low is not None else DEFAULT_LOW_PERCENT
    refill = refill if refill is not None else DEFAULT_REFILL_PERCENT
    if (
        "low_threshold_percent" not in errors
        and "refill_threshold_percent" not in errors
        and not refill < low
    ):
        errors["refill_threshold_percent"] = "Must be lower than low_threshold_percent."

    if errors or name is None or baseline is None:
        raise validation_error(errors)
    return NewFood(
        name=name,
        baseline_weight_g=baseline,
        device_code=device_code,
        low_threshold_percent=low,
        refill_threshold_percent=refill,
    )


def parse_refill(payload: Any) -> RefillRequest:
    """Validate "record a refill".

    ``baseline_weight_g`` is what the chef decided should now count as 100%.
    ``amount_g`` (food added) is optional: when it is missing, the server works
    it out from the tray sensor.
    """
    data = require_object(payload)
    errors = unknown_field_errors(data, {"baseline_weight_g", "amount_g", "note"})
    baseline = read_grams(data, "baseline_weight_g", errors)
    amount = read_grams(data, "amount_g", errors, required=False)
    note = read_display_text(data, "note", errors, min_length=0, max_length=255, required=False)
    if errors or baseline is None:
        raise validation_error(errors)
    return RefillRequest(baseline_weight_g=baseline, amount_g=amount, note=note)


def parse_food_update(payload: Any) -> FoodUpdate:
    """Validate "edit a dish": a new name and/or new alert levels.

    The 100% weight is NOT editable here. It changes only through a refill,
    because every 100% must stay in the preparation history that the reports
    are built from. Sending ``baseline_weight_g`` gets a specific message.
    """
    data = require_object(payload)
    errors: dict[str, str] = {}
    if "baseline_weight_g" in data:
        errors["baseline_weight_g"] = "Cannot be edited. Record a refill to set a new 100%."
    errors.update(
        unknown_field_errors(
            {k: v for k, v in data.items() if k != "baseline_weight_g"},
            {"name", "low_threshold_percent", "refill_threshold_percent"},
        )
    )
    # A "name" key must carry a real name: a blank one is an error, not "no change".
    name = read_display_text(
        data, "name", errors, min_length=1, max_length=100, required="name" in data
    )
    low = read_decimal(
        data, "low_threshold_percent", errors, low=0, high=100, required=False
    )
    refill = read_decimal(
        data, "refill_threshold_percent", errors, low=0, high=100, required=False
    )
    if (
        low is not None
        and refill is not None
        and "low_threshold_percent" not in errors
        and "refill_threshold_percent" not in errors
        and not refill < low
    ):
        errors["refill_threshold_percent"] = "Must be lower than low_threshold_percent."
    if not errors and name is None and low is None and refill is None:
        errors["body"] = "Send at least one field to change."
    if errors:
        raise validation_error(errors)
    return FoodUpdate(name=name, low_threshold_percent=low, refill_threshold_percent=refill)
