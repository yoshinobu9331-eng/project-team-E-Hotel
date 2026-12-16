"""Turn service results into JSON-ready dictionaries.

Weights and percents are sent as JSON numbers (the database holds exact
decimals with two places). Times are UTC ISO 8601 with a trailing ``Z``; the
dashboard converts them to local time for display.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.repositories.customer_repo import Counts
from app.repositories.preparation_repo import PreparationRow
from app.repositories.reservation_repo import ReservationRecord
from app.repositories.report_repo import RefillHistoryRow, WasteHistoryRow
from app.services.dashboard_service import Dashboard
from app.services.food_service import FoodState, RefillResult
from app.services.waste_service import WasteResult


def num(value: Decimal | None) -> float | None:
    """A Decimal as a JSON number (None stays None)."""
    return float(value) if value is not None else None


def iso(moment: datetime | None) -> str | None:
    """A naive-UTC datetime as ``2026-12-01T09:30:00.123Z``."""
    if moment is None:
        return None
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def food_json(state: FoodState) -> dict[str, Any]:
    device = state.device
    return {
        "id": state.id,
        "name": state.name,
        "baseline_weight_g": num(state.baseline_weight_g),
        "thresholds": {
            "low_percent": num(state.low_threshold_percent),
            "refill_percent": num(state.refill_threshold_percent),
        },
        "net_weight_g": num(state.net_weight_g),
        "remaining_percent": num(state.remaining_percent),
        "status": state.status,
        "alert": state.alert,
        "last_reading_at": iso(state.last_reading_at),
        "device": (
            {
                "code": device.code,
                "online": device.online,
                "last_seen_at": iso(device.last_seen_at),
                "reading_age_seconds": device.reading_age_seconds,
            }
            if device is not None
            else None
        ),
    }


def refill_json(result: RefillResult) -> dict[str, Any]:
    return {
        "id": result.record_id,
        "amount_g": num(result.amount_g),
        "weight_before_g": num(result.weight_before_g),
        "baseline_weight_g": num(result.baseline_weight_g),
        "recorded_at": iso(result.recorded_at),
    }


def preparation_json(row: PreparationRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "type": row.record_type,
        "amount_g": num(row.amount_g),
        "weight_before_g": num(row.weight_before_g),
        "baseline_weight_g": num(row.baseline_weight_g),
        "note": row.note,
        "recorded_by": row.recorded_by,
        "recorded_at": iso(row.recorded_at),
    }


def counts_json(counts: Counts) -> dict[str, Any]:
    return {
        "current_count": counts.current_count,
        "expected_count": counts.expected_count,
        "updated_at": iso(counts.updated_at),
    }


def reservation_json(reservation: ReservationRecord) -> dict[str, Any]:
    return {
        "id": reservation.id,
        "party_size": reservation.party_size,
        "reference_label": reservation.reference_label,
        "reservation_time": iso(reservation.reservation_time),
        "status": reservation.status,
    }


def dashboard_json(dashboard: Dashboard) -> dict[str, Any]:
    return {
        "server_time": iso(dashboard.server_time),
        "foods": [food_json(food) for food in dashboard.foods],
        "alerts": [
            {
                "food_id": food.id,
                "name": food.name,
                "remaining_percent": num(food.remaining_percent),
            }
            for food in dashboard.alerts
        ],
        "summary": {
            "foods_total": len(dashboard.foods),
            "status_counts": dashboard.status_counts,
            "devices_offline": dashboard.devices_offline,
        },
        "customers": counts_json(dashboard.counts),
        "reservations": [reservation_json(r) for r in dashboard.reservations],
    }


def waste_result_json(result: WasteResult) -> dict[str, Any]:
    return {
        "id": result.record_id,
        "food_id": result.food_id,
        "leftover_weight_g": num(result.leftover_weight_g),
        "discarded_weight_g": num(result.discarded_weight_g),
        "reason": result.reason,
        "recorded_at": iso(result.recorded_at),
    }


def refill_history_json(row: RefillHistoryRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "food_id": row.food_id,
        "food_name": row.food_name,
        "type": row.record_type,
        "amount_g": num(row.amount_g),
        "weight_before_g": num(row.weight_before_g),
        "baseline_weight_g": num(row.baseline_weight_g),
        "note": row.note,
        "recorded_by": row.recorded_by,
        "recorded_at": iso(row.recorded_at),
    }


def waste_history_json(row: WasteHistoryRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "food_id": row.food_id,
        "food_name": row.food_name,
        "leftover_weight_g": num(row.leftover_g),
        "discarded_weight_g": num(row.discarded_g),
        "reason": row.reason,
        "note": row.note,
        "recorded_by": row.recorded_by,
        "recorded_at": iso(row.recorded_at),
    }


def report_json(value: Any) -> Any:
    """Convert a report (nested dicts and lists with Decimal and date values) for JSON.

    Decimals become numbers, dates become ``YYYY-MM-DD``. Anything else is left alone.
    """
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, date) and not isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: report_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [report_json(item) for item in value]
    return value
