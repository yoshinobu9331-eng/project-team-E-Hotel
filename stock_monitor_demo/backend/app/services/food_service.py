"""Dish management: status calculation, adding, deleting, and refills.

The 100% baseline is not fixed. The chef sets it when adding a dish and again
at every refill (for example after judging how many customers are expected and
how long until closing), so the percent is always measured against the CURRENT
baseline, and every baseline that was ever chosen is kept in
``preparation_records``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from app import timeutil
from app.exceptions import ApiError
from app.repositories import (
    db,
    device_repo,
    food_repo,
    preparation_repo,
    weight_repo,
)
from app.repositories.device_repo import DeviceRecord
from app.repositories.food_repo import FoodView
from app.repositories.preparation_repo import PreparationRow
from app.schemas.food_schema import FoodUpdate, NewFood, RefillRequest
from app.services import audit_service
from app.services.weight_service import percent_of_baseline

logger = logging.getLogger(__name__)

STATUS_NORMAL = "normal"
STATUS_LOW = "low"
STATUS_REFILL_REQUIRED = "refill_required"
STATUS_NO_DATA = "no_data"

_CENT = Decimal("0.01")


@dataclass(frozen=True)
class DeviceState:
    code: str
    online: bool
    last_seen_at: datetime | None
    reading_age_seconds: int | None


@dataclass(frozen=True)
class FoodState:
    id: int
    name: str
    baseline_weight_g: Decimal
    low_threshold_percent: Decimal
    refill_threshold_percent: Decimal
    net_weight_g: Decimal | None
    remaining_percent: Decimal | None
    status: str
    device: DeviceState | None
    last_reading_at: datetime | None

    @property
    def alert(self) -> bool:
        """True when the chef must be warned (remaining food at or below the refill level)."""
        return self.status == STATUS_REFILL_REQUIRED


@dataclass(frozen=True)
class RefillPolicy:
    lookback_minutes: int
    reading_max_age_seconds: int


@dataclass(frozen=True)
class RefillResult:
    record_id: int
    amount_g: Decimal
    weight_before_g: Decimal | None
    baseline_weight_g: Decimal
    recorded_at: datetime


@dataclass(frozen=True)
class PreparationPage:
    items: list[PreparationRow]
    has_more: bool


def compute_status(
    percent: Decimal | None, low_threshold: Decimal, refill_threshold: Decimal
) -> str:
    """Normal above the low level, Low above the refill level, otherwise Refill Required."""
    if percent is None:
        return STATUS_NO_DATA
    if percent <= refill_threshold:
        return STATUS_REFILL_REQUIRED
    if percent <= low_threshold:
        return STATUS_LOW
    return STATUS_NORMAL


def build_state(view: FoodView, now: datetime, offline_seconds: int) -> FoodState:
    """Combine a dish row with the current time into what the dashboard shows."""
    percent = (
        percent_of_baseline(view.latest_net_weight_g, view.current_baseline_g)
        if view.latest_net_weight_g is not None
        else None
    )
    device: DeviceState | None = None
    if view.device_code is not None:
        age = (
            max(int((now - view.last_seen_at).total_seconds()), 0)
            if view.last_seen_at is not None
            else None
        )
        device = DeviceState(
            code=view.device_code,
            online=age is not None and age <= offline_seconds,
            last_seen_at=view.last_seen_at,
            reading_age_seconds=age,
        )
    return FoodState(
        id=view.id,
        name=view.name,
        baseline_weight_g=view.current_baseline_g,
        low_threshold_percent=view.low_threshold_percent,
        refill_threshold_percent=view.refill_threshold_percent,
        net_weight_g=view.latest_net_weight_g,
        remaining_percent=percent,
        status=compute_status(
            percent, view.low_threshold_percent, view.refill_threshold_percent
        ),
        device=device,
        last_reading_at=view.latest_measured_at,
    )


def _food_not_found() -> ApiError:
    return ApiError(404, "food_not_found", "The dish was not found.")


def list_foods(*, offline_seconds: int) -> list[FoodState]:
    """Every dish that has not been deleted, with its current status."""
    now = timeutil.utcnow()
    with db.get_connection() as connection:
        views = food_repo.list_active_views(connection)
    return [build_state(view, now, offline_seconds) for view in views]


def get_food(food_id: int, *, offline_seconds: int) -> FoodState:
    """One dish with its current status. Raises 404 if it does not exist or was deleted."""
    now = timeutil.utcnow()
    with db.get_connection() as connection:
        view = food_repo.get_active_view(connection, food_id)
    if view is None:
        raise _food_not_found()
    return build_state(view, now, offline_seconds)


def _check_baseline_fits_tray(baseline_g: Decimal, device: DeviceRecord) -> None:
    """Tray + a full 100% of food must stay within the load cell limit set for the device."""
    if baseline_g + device.tray_tare_g > device.max_weight_g:
        raise ApiError(
            422,
            "baseline_exceeds_device_limit",
            "The weight is too high for this tray's load cell limit.",
        )


def create_food(new: NewFood, *, user_id: int, client_ip: str | None) -> int:
    """Add a dish (and put it on a tray if ``device_code`` was given).

    Everything happens in one transaction: the dish, its first preparation
    record (which holds the first 100%), the tray assignment and the audit entry.

    Raises:
        ApiError: 409 name already used or tray already has a dish; 422 unknown
            tray or a baseline that does not fit the tray's limit.
    """
    now = timeutil.utcnow()
    with db.transaction() as connection:
        device: DeviceRecord | None = None
        if new.device_code is not None:
            device = device_repo.get_by_code(connection, new.device_code)
            if device is None or not device.is_active:
                raise ApiError(422, "device_not_found", "No active device has that code.")
            if device.food_id is not None:
                raise ApiError(
                    409,
                    "device_in_use",
                    "That tray already has a dish. Delete the old dish first.",
                )
            _check_baseline_fits_tray(new.baseline_weight_g, device)

        try:
            food_id = food_repo.insert_food(
                connection,
                name=new.name,
                baseline_g=new.baseline_weight_g,
                low_threshold_percent=new.low_threshold_percent,
                refill_threshold_percent=new.refill_threshold_percent,
                created_by=user_id,
            )
        except food_repo.DuplicateFoodNameError:
            raise ApiError(
                409, "food_name_taken", "A dish with this name already exists."
            ) from None

        preparation_repo.insert_record(
            connection,
            food_id=food_id,
            record_type="initial",
            amount_g=new.baseline_weight_g,
            weight_before_g=None,
            baseline_weight_g=new.baseline_weight_g,
            note=None,
            recorded_by=user_id,
            recorded_at=now,
        )

        if device is not None and not device_repo.assign_food(connection, device.id, food_id):
            # Someone else took the tray a moment ago. Raising undoes everything.
            raise ApiError(
                409, "device_in_use", "That tray already has a dish. Delete the old dish first."
            )

        audit_service.record(
            connection,
            "food_created",
            user_id=user_id,
            entity_type="food",
            entity_id=food_id,
            details={"baseline_g": str(new.baseline_weight_g), "device": new.device_code},
            ip_address=client_ip,
        )
    return food_id


def delete_food(food_id: int, *, user_id: int, client_ip: str | None) -> None:
    """Hide a dish and free its tray. History is kept.

    Raises:
        ApiError: 404 if the dish does not exist or was already deleted.
    """
    now = timeutil.utcnow()
    with db.transaction() as connection:
        food = food_repo.get_active_for_update(connection, food_id)
        if food is None:
            raise _food_not_found()
        food_repo.soft_delete(connection, food_id, user_id, now)
        device_repo.clear_food(connection, food_id)
        audit_service.record(
            connection,
            "food_deleted",
            user_id=user_id,
            entity_type="food",
            entity_id=food_id,
            details={"name": food.name},
            ip_address=client_ip,
        )


def update_food(
    food_id: int, update: FoodUpdate, *, user_id: int, client_ip: str | None
) -> None:
    """Rename a dish and/or change its alert levels.

    The dish row is locked first. The 100% weight is not touched here (only a
    refill changes it). The old and new values go into the audit log.

    Raises:
        ApiError: 404 unknown dish; 409 name already used by another dish;
            422 the resulting levels are not "refill % < low % <= 100".
    """
    with db.transaction() as connection:
        food = food_repo.get_active_for_update(connection, food_id)
        thresholds = food_repo.get_thresholds(connection, food_id) if food else None
        if food is None or thresholds is None:
            raise _food_not_found()
        old_low, old_refill = thresholds
        new_name = update.name if update.name is not None else food.name
        new_low = update.low_threshold_percent if update.low_threshold_percent is not None else old_low
        new_refill = (
            update.refill_threshold_percent
            if update.refill_threshold_percent is not None
            else old_refill
        )
        if not (0 < new_refill < new_low <= 100):
            raise ApiError(
                422,
                "invalid_thresholds",
                "The refill level must be lower than the low level, and the low level at most 100%.",
            )
        try:
            food_repo.update_details(
                connection,
                food_id,
                name=new_name,
                low_threshold_percent=new_low,
                refill_threshold_percent=new_refill,
            )
        except food_repo.DuplicateFoodNameError:
            raise ApiError(
                409, "food_name_taken", "A dish with this name already exists."
            ) from None
        audit_service.record(
            connection,
            "food_updated",
            user_id=user_id,
            entity_type="food",
            entity_id=food_id,
            details={
                "old_name": food.name,
                "new_name": new_name,
                "old_low_percent": str(old_low),
                "new_low_percent": str(new_low),
                "old_refill_percent": str(old_refill),
                "new_refill_percent": str(new_refill),
            },
            ip_address=client_ip,
        )


def _amount_from_sensor(
    connection: Any,
    food_id: int,
    device: DeviceRecord | None,
    now: datetime,
    policy: RefillPolicy,
) -> tuple[Decimal, Decimal]:
    """Work out how much food was added, from the tray's own measurements.

    The tray keeps reporting while the chef refills, so the amount added is the
    latest food weight minus the lowest food weight seen just before it. Only
    readings after the previous refill (and within the lookback window) count,
    so an earlier refill is never counted twice.

    Returns:
        (amount added, weight just before the refill), both in grams.

    Raises:
        ApiError: 422 when the sensor cannot answer; the chef then enters the
            amount by hand.
    """
    if device is None:
        raise ApiError(
            422,
            "sensor_unavailable",
            "No tray is assigned to this dish. Enter the amount added.",
        )
    latest = weight_repo.get_latest_for_food(connection, food_id)
    if (
        latest is None
        or (now - latest.received_at).total_seconds() > policy.reading_max_age_seconds
    ):
        raise ApiError(
            422,
            "sensor_unavailable",
            "The tray weight cannot be read right now. Enter the amount added.",
        )

    since = now - timedelta(minutes=policy.lookback_minutes)
    last_record_at = preparation_repo.get_last_recorded_at(connection, food_id)
    if last_record_at is not None and last_record_at > since:
        since = last_record_at

    lowest = weight_repo.get_min_net_since(connection, food_id, since)
    if lowest is None or latest.net_weight_g - lowest <= 0:
        raise ApiError(
            422,
            "no_increase_detected",
            "The tray weight has not increased. Add the food first, or enter the amount added.",
        )
    return (latest.net_weight_g - lowest).quantize(_CENT), lowest


def record_refill(
    food_id: int,
    request: RefillRequest,
    *,
    user_id: int,
    policy: RefillPolicy,
    client_ip: str | None,
) -> RefillResult:
    """Record a refill and set the chef's new 100%.

    The refill record and the new baseline are saved in ONE transaction, so the
    history and the dish can never disagree. The dish row is locked first, so
    two refills at the same moment run one after the other.

    Raises:
        ApiError: 404 unknown dish; 422 baseline too heavy for the tray, or the
            amount could not be worked out from the sensor.
    """
    now = timeutil.utcnow()
    with db.transaction() as connection:
        food = food_repo.get_active_for_update(connection, food_id)
        if food is None:
            raise _food_not_found()

        device = device_repo.get_active_by_food_id(connection, food_id)
        if device is not None:
            _check_baseline_fits_tray(request.baseline_weight_g, device)

        amount = request.amount_g
        weight_before: Decimal | None = None
        if amount is None:
            amount, weight_before = _amount_from_sensor(
                connection, food_id, device, now, policy
            )

        record_id = preparation_repo.insert_record(
            connection,
            food_id=food_id,
            record_type="refill",
            amount_g=amount,
            weight_before_g=weight_before,
            baseline_weight_g=request.baseline_weight_g,
            note=request.note,
            recorded_by=user_id,
            recorded_at=now,
        )
        food_repo.update_baseline(connection, food_id, request.baseline_weight_g)
        audit_service.record(
            connection,
            "food_refilled",
            user_id=user_id,
            entity_type="food",
            entity_id=food_id,
            details={
                "amount_g": str(amount),
                "old_baseline_g": str(food.current_baseline_g),
                "new_baseline_g": str(request.baseline_weight_g),
                "amount_source": "sensor" if request.amount_g is None else "manual",
            },
            ip_address=client_ip,
        )
    return RefillResult(
        record_id=record_id,
        amount_g=amount,
        weight_before_g=weight_before,
        baseline_weight_g=request.baseline_weight_g,
        recorded_at=now,
    )


def list_preparation_records(food_id: int, *, limit: int, offset: int) -> PreparationPage:
    """The dish's preparation and refill history, newest first.

    Raises:
        ApiError: 404 if the dish does not exist or was deleted.
    """
    with db.get_connection() as connection:
        if food_repo.get_active_by_id(connection, food_id) is None:
            raise _food_not_found()
        # One extra row tells us whether another page exists.
        rows = preparation_repo.list_for_food(connection, food_id, limit + 1, offset)
    return PreparationPage(items=rows[:limit], has_more=len(rows) > limit)
