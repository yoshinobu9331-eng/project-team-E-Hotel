"""Processing and storing a weight measurement."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from app import timeutil
from app.exceptions import ApiError
from app.repositories import db, device_repo, food_repo, weight_repo
from app.repositories.device_repo import DeviceRecord
from app.schemas.sensor_schema import SensorReading

logger = logging.getLogger(__name__)

_ZERO = Decimal("0.00")
_CENT = Decimal("0.01")
_MAX_PERCENT = Decimal("9999.99")  # fits DECIMAL(6, 2)


@dataclass(frozen=True)
class MeasurementResult:
    record_id: int
    food_id: int | None
    net_weight_g: Decimal | None
    remaining_percent: Decimal | None


def calculate_net_and_percent(
    gross_g: Decimal, tray_tare_g: Decimal, baseline_g: Decimal
) -> tuple[Decimal, Decimal | None]:
    """Food weight and percent of the current 100% baseline.

    The net weight never goes below zero (sensor noise or a lifted tray). The
    percent can exceed 100 when more food than the baseline is on the tray.
    """
    net = max(gross_g - tray_tare_g, _ZERO).quantize(_CENT, ROUND_HALF_UP)
    return net, percent_of_baseline(net, baseline_g)


def percent_of_baseline(net_g: Decimal, baseline_g: Decimal) -> Decimal | None:
    """``net_g`` as a percent of the 100% baseline, rounded to 0.01 and capped.

    Returns None when there is no usable baseline.
    """
    if baseline_g <= 0:
        return None
    percent = (net_g / baseline_g * 100).quantize(_CENT, ROUND_HALF_UP)
    return min(percent, _MAX_PERCENT)


def record_measurement(
    device: DeviceRecord, reading: SensorReading, *, client_ip: str | None
) -> MeasurementResult:
    """Validate against the device's limits, then store the measurement.

    Order matters: the weight limit is checked first, so a rejected reading does
    not use up its sequence number. Then, in ONE transaction, the sequence number
    is claimed and the record is inserted. If anything fails, both are undone.

    Raises:
        ApiError: 422 weight above this device's maximum; 409 duplicate or
            replayed sequence number.
        DatabaseUnavailableError: the database could not be used.
    """
    if reading.gross_weight_g > device.max_weight_g:
        logger.warning(
            "Out-of-range weight from device %s: %s g (device maximum %s g) from %s",
            device.id,
            reading.gross_weight_g,
            device.max_weight_g,
            client_ip,
        )
        raise ApiError(
            422,
            "weight_out_of_range",
            "The weight is outside the allowed range for this device.",
        )

    now = timeutil.utcnow()
    with db.transaction() as connection:
        if not device_repo.claim_sequence(connection, device.id, reading.sequence, now):
            logger.warning(
                "Duplicate or replayed sequence %s from device %s (%s)",
                reading.sequence,
                device.id,
                client_ip,
            )
            raise ApiError(
                409,
                "duplicate_sequence",
                "This sequence number was already used. Send a higher one.",
            )

        food = (
            food_repo.get_active_by_id(connection, device.food_id)
            if device.food_id is not None
            else None
        )
        net: Decimal | None = None
        percent: Decimal | None = None
        if food is not None:
            net, percent = calculate_net_and_percent(
                reading.gross_weight_g, device.tray_tare_g, food.current_baseline_g
            )

        try:
            record_id = weight_repo.insert_weight_record(
                connection,
                device_id=device.id,
                food_id=food.id if food is not None else None,
                sequence_number=reading.sequence,
                gross_weight_g=reading.gross_weight_g,
                net_weight_g=net,
                remaining_percent=percent,
                is_heartbeat=reading.is_heartbeat,
                measured_at=reading.measured_at,
                received_at=now,
            )
        except weight_repo.DuplicateSequenceError:
            raise ApiError(
                409,
                "duplicate_sequence",
                "This sequence number was already used. Send a higher one.",
            ) from None

    return MeasurementResult(
        record_id=record_id,
        food_id=food.id if food is not None else None,
        net_weight_g=net,
        remaining_percent=percent,
    )
