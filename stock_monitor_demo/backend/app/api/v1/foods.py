"""Dish endpoints (chef and manager).

All require a logged-in chef or manager. State-changing requests also require
the CSRF token (header ``X-CSRFToken``), because the session cookie is used.

GET    /api/v1/foods                      every dish with remaining % and status
GET    /api/v1/foods/<id>                 one dish
POST   /api/v1/foods                      add a dish (name + first weight = 100%)
PATCH  /api/v1/foods/<id>                 edit name and/or alert levels (not the 100%)
DELETE /api/v1/foods/<id>                 delete a dish (history is kept)
POST   /api/v1/foods/<id>/refills         record a refill and set the new 100%
GET    /api/v1/foods/<id>/refills         preparation and refill history
"""

from __future__ import annotations

from flask import Blueprint, Response, current_app, jsonify, request

from app.api.helpers import read_json_object
from app.api.serializers import food_json, preparation_json, refill_json
from app.schemas.common import read_paging
from app.schemas.food_schema import parse_food_update, parse_new_food, parse_refill
from app.security.access import current_user, login_required
from app.services import food_service

foods_bp = Blueprint("foods", __name__, url_prefix="/api/v1/foods")

# Database IDs are BIGINT; a larger number can never exist, so the URL does not match.
_ID = "<int(min=1, max=9223372036854775807):food_id>"


def _offline_seconds() -> int:
    return current_app.config["DEVICE_OFFLINE_SECONDS"]


@foods_bp.get("")
@login_required
def list_foods() -> Response:
    """Every dish that has not been deleted, with its current status."""
    foods = food_service.list_foods(offline_seconds=_offline_seconds())
    return jsonify(foods=[food_json(food) for food in foods])


@foods_bp.get(f"/{_ID}")
@login_required
def get_food(food_id: int) -> Response:
    """One dish."""
    return jsonify(food=food_json(food_service.get_food(food_id, offline_seconds=_offline_seconds())))


@foods_bp.post("")
@login_required
def create_food() -> tuple[Response, int]:
    """Add a dish. Body: ``name``, ``baseline_weight_g``; optional ``device_code``."""
    new_food = parse_new_food(read_json_object())
    user = current_user()
    food_id = food_service.create_food(
        new_food, user_id=user.id, client_ip=request.remote_addr
    )
    food = food_service.get_food(food_id, offline_seconds=_offline_seconds())
    return jsonify(food=food_json(food)), 201


@foods_bp.patch(f"/{_ID}")
@login_required
def update_food(food_id: int) -> Response:
    """Edit a dish. Body: any of ``name``, ``low_threshold_percent``, ``refill_threshold_percent``.

    The 100% weight changes only through a refill (it is part of the history).
    """
    update = parse_food_update(read_json_object())
    user = current_user()
    food_service.update_food(food_id, update, user_id=user.id, client_ip=request.remote_addr)
    food = food_service.get_food(food_id, offline_seconds=_offline_seconds())
    return jsonify(food=food_json(food))


@foods_bp.delete(f"/{_ID}")
@login_required
def delete_food(food_id: int) -> Response:
    """Delete a dish. It disappears from the dashboard; its history stays."""
    user = current_user()
    food_service.delete_food(food_id, user_id=user.id, client_ip=request.remote_addr)
    return jsonify(status="deleted", id=food_id)


@foods_bp.post(f"/{_ID}/refills")
@login_required
def create_refill(food_id: int) -> tuple[Response, int]:
    """Record a refill. Body: ``baseline_weight_g`` (the new 100%); optional ``amount_g``, ``note``."""
    refill = parse_refill(read_json_object())
    user = current_user()
    policy = food_service.RefillPolicy(
        lookback_minutes=current_app.config["REFILL_LOOKBACK_MINUTES"],
        reading_max_age_seconds=current_app.config["DEVICE_OFFLINE_SECONDS"],
    )
    result = food_service.record_refill(
        food_id, refill, user_id=user.id, policy=policy, client_ip=request.remote_addr
    )
    return jsonify(refill=refill_json(result)), 201


@foods_bp.get(f"/{_ID}/refills")
@login_required
def list_refills(food_id: int) -> Response:
    """History of the first preparation and every refill, newest first."""
    limit, offset = read_paging(request.args)
    page = food_service.list_preparation_records(food_id, limit=limit, offset=offset)
    return jsonify(
        records=[preparation_json(row) for row in page.items],
        limit=limit,
        offset=offset,
        has_more=page.has_more,
    )
