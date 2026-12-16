"""Recording food loss (leftover and discarded food)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from app import timeutil
from app.exceptions import ApiError
from app.repositories import db, food_repo, waste_repo
from app.schemas.waste_schema import NewWaste
from app.services import audit_service


@dataclass(frozen=True)
class WasteResult:
    record_id: int
    food_id: int
    leftover_weight_g: Decimal
    discarded_weight_g: Decimal
    reason: str
    recorded_at: datetime


def record_waste(new: NewWaste, *, user_id: int, client_ip: str | None) -> WasteResult:
    """Append a food-loss record and an audit entry in one transaction.

    Raises:
        ApiError: 404 ``food_not_found`` if the dish does not exist or was deleted.
            Record the loss BEFORE deleting the dish.
    """
    now = timeutil.utcnow()
    with db.transaction() as connection:
        food = food_repo.get_active_by_id(connection, new.food_id)
        if food is None:
            raise ApiError(404, "food_not_found", "The dish was not found.")
        record_id = waste_repo.insert_record(
            connection,
            food_id=new.food_id,
            leftover_weight_g=new.leftover_weight_g,
            discarded_weight_g=new.discarded_weight_g,
            reason=new.reason,
            note=new.note,
            recorded_by=user_id,
            recorded_at=now,
        )
        audit_service.record(
            connection,
            "waste_recorded",
            user_id=user_id,
            entity_type="waste_record",
            entity_id=record_id,
            details={
                "food_id": new.food_id,
                "leftover_weight_g": str(new.leftover_weight_g),
                "discarded_weight_g": str(new.discarded_weight_g),
                "reason": new.reason,
            },
            ip_address=client_ip,
        )
    return WasteResult(
        record_id=record_id,
        food_id=new.food_id,
        leftover_weight_g=new.leftover_weight_g,
        discarded_weight_g=new.discarded_weight_g,
        reason=new.reason,
        recorded_at=now,
    )
