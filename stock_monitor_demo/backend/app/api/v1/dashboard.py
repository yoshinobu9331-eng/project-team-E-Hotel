"""Live dashboard (chef and manager).

GET /api/v1/dashboard   dishes with status, refill alerts, headcount, reservations

One request returns everything the screens refresh every few seconds, so the
browser polls a single endpoint. Alerts are the dishes at or below their refill
percent; the page plays the sound when a NEW dish appears in ``alerts``.
"""

from __future__ import annotations

from flask import Blueprint, Response, current_app, jsonify

from app.api.serializers import dashboard_json
from app.security.access import login_required
from app.services import dashboard_service

dashboard_bp = Blueprint("dashboard", __name__, url_prefix="/api/v1/dashboard")


@dashboard_bp.get("")
@login_required
def get_dashboard() -> Response:
    dashboard = dashboard_service.get_dashboard(
        offline_seconds=current_app.config["DEVICE_OFFLINE_SECONDS"]
    )
    response = jsonify(dashboard_json(dashboard))
    response.headers["Cache-Control"] = "no-store"
    return response
