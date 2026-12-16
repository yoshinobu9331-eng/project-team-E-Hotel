"""The live dashboard: everything the chef and manager screens poll for, in one call."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from app import timeutil
from app.repositories.customer_repo import Counts
from app.repositories.reservation_repo import ReservationRecord
from app.services import customer_service, food_service
from app.services.food_service import FoodState


@dataclass(frozen=True)
class Dashboard:
    server_time: datetime
    foods: list[FoodState]
    alerts: list[FoodState]
    status_counts: dict[str, int]
    devices_offline: int
    counts: Counts
    reservations: list[ReservationRecord]


def get_dashboard(*, offline_seconds: int) -> Dashboard:
    """Dishes (with status), the dishes that need a refill now, and the headcount."""
    foods = food_service.list_foods(offline_seconds=offline_seconds)
    overview = customer_service.get_overview()
    status_counts = {
        food_service.STATUS_NORMAL: 0,
        food_service.STATUS_LOW: 0,
        food_service.STATUS_REFILL_REQUIRED: 0,
        food_service.STATUS_NO_DATA: 0,
    }
    for food in foods:
        status_counts[food.status] += 1
    return Dashboard(
        server_time=timeutil.utcnow(),
        foods=foods,
        alerts=[food for food in foods if food.alert],
        status_counts=status_counts,
        devices_offline=sum(1 for f in foods if f.device is not None and not f.device.online),
        counts=overview.counts,
        reservations=overview.reservations,
    )
