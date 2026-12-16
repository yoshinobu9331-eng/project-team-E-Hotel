"""Record food loss (chef and manager).

POST /api/v1/waste   body: food_id, leftover_weight_g, discarded_weight_g,
                     optional reason (end_of_service | expired | spoiled | other), note

Record the loss BEFORE deleting the dish. The manager reads the history and
totals from /api/v1/reports/waste and /api/v1/reports/summary.
"""

from __future__ import annotations

from flask import Blueprint, Response, jsonify, request

from app.api.helpers import read_json_object
from app.api.serializers import waste_result_json
from app.schemas.waste_schema import parse_new_waste
from app.security.access import current_user, login_required
from app.services import waste_service

waste_bp = Blueprint("waste", __name__, url_prefix="/api/v1/waste")


@waste_bp.post("")
@login_required
def create_waste_record() -> tuple[Response, int]:
    new = parse_new_waste(read_json_object())
    user = current_user()
    result = waste_service.record_waste(new, user_id=user.id, client_ip=request.remote_addr)
    return jsonify(waste=waste_result_json(result)), 201
