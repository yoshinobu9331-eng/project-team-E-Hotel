"""Headcount and reservation endpoints (chef and manager).

All require a logged-in chef or manager and the CSRF token on POST.

GET  /api/v1/customers                         live counts + reservations waiting
POST /api/v1/customers/walk-ins                a group arrives        (current +n)
POST /api/v1/customers/checkouts               a group leaves         (current -n)
POST /api/v1/reservations                      confirm a reservation  (expected +n)
POST /api/v1/reservations/<id>/cancel          cancel                 (expected -n)
POST /api/v1/reservations/<id>/check-in        reserved group arrives (expected -n, current +n)
"""

from __future__ import annotations

from datetime import datetime

from flask import Blueprint, Response, jsonify

from app import timeutil
from app.api.helpers import read_json_object
from app.api.serializers import counts_json, reservation_json
from app.schemas.customer_schema import parse_new_reservation, parse_party_size
from app.security.access import current_user, login_required
from app.services import customer_service

customers_bp = Blueprint("customers", __name__, url_prefix="/api/v1")

_ID = "<int(min=1, max=9223372036854775807):reservation_id>"


def _now() -> datetime:
    return timeutil.utcnow()


@customers_bp.get("/customers")
@login_required
def get_customers() -> Response:
    """Live counts and the reservations that have not arrived yet."""
    overview = customer_service.get_overview()
    return jsonify(
        counts=counts_json(overview.counts),
        reservations=[reservation_json(item) for item in overview.reservations],
    )


@customers_bp.post("/customers/walk-ins")
@login_required
def walk_in() -> tuple[Response, int]:
    """Body: ``{"party_size": n}``."""
    party_size = parse_party_size(read_json_object())
    counts = customer_service.record_walk_in(party_size, user_id=current_user().id)
    return jsonify(counts=counts_json(counts)), 201


@customers_bp.post("/customers/checkouts")
@login_required
def checkout() -> tuple[Response, int]:
    """Body: ``{"party_size": n}``. 409 if more people leave than are inside."""
    party_size = parse_party_size(read_json_object())
    counts = customer_service.record_checkout(party_size, user_id=current_user().id)
    return jsonify(counts=counts_json(counts)), 201


@customers_bp.post("/reservations")
@login_required
def create_reservation() -> tuple[Response, int]:
    """Body: ``party_size``; optional ``reference_label`` and ``reservation_time``."""
    new_reservation = parse_new_reservation(read_json_object(), now=_now())
    reservation, counts = customer_service.create_reservation(
        new_reservation, user_id=current_user().id
    )
    return (
        jsonify(reservation=reservation_json(reservation), counts=counts_json(counts)),
        201,
    )


@customers_bp.post(f"/reservations/{_ID}/cancel")
@login_required
def cancel_reservation(reservation_id: int) -> Response:
    """Cancel a confirmed reservation."""
    counts = customer_service.cancel_reservation(reservation_id, user_id=current_user().id)
    return jsonify(status="cancelled", counts=counts_json(counts))


@customers_bp.post(f"/reservations/{_ID}/check-in")
@login_required
def check_in_reservation(reservation_id: int) -> Response:
    """The reserved group arrived."""
    counts = customer_service.check_in_reservation(
        reservation_id, user_id=current_user().id
    )
    return jsonify(status="checked_in", counts=counts_json(counts))
