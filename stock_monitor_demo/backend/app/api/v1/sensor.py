"""Sensor endpoint used by the Raspberry Pi.

POST /api/v1/sensor/weight

Purpose:   Store one weight measurement (sent when the weight changes, plus a
           periodic heartbeat).
Auth:      Device credentials in headers (X-Device-ID and Authorization:
           Bearer <token>). Enforced before the body is read. No cookies, so
           CSRF protection does not apply to this blueprint.
Request:   {"sequence": 1234, "measured_at": "2026-11-29T12:00:00.123Z",
            "gross_weight_g": 5231.4, "heartbeat": false}
Responses: 201 {"status": "accepted", "record_id": 77}
           400 invalid data, 401 bad credentials, 409 duplicate or replayed
           sequence, 413 body too large, 415 not JSON, 422 weight outside this
           device's range, 429 too many requests, 503 database unavailable.
Pi rule:   2xx or 409 means "delivered, remove it from the queue". 400 or 422
           means "this reading is bad, drop it". 401 means "stop and alert".
           429, 503 and network errors mean "keep it and retry later".
Limits:    A per-IP request limit, plus a stricter one that counts only
           failed authentications.
"""

from __future__ import annotations

from datetime import timedelta

from flask import Blueprint, Response, current_app, g, jsonify, request

from app import timeutil
from app.api.helpers import read_json_object
from app.extensions import limiter
from app.schemas.sensor_schema import parse_sensor_reading
from app.security.access import device_required
from app.services import weight_service

sensor_bp = Blueprint("sensor", __name__, url_prefix="/api/v1/sensor")


@sensor_bp.post("/weight")
@limiter.limit(lambda: current_app.config["SENSOR_RATE_LIMIT"])
@limiter.limit(
    lambda: current_app.config["SENSOR_AUTH_FAILURE_LIMIT"],
    deduct_when=lambda response: response.status_code == 401,
)
@device_required  # must stay BELOW the limiters so failed logins are counted
def submit_weight() -> tuple[Response, int]:
    """Validate and store one measurement from the authenticated device."""
    config = current_app.config
    reading = parse_sensor_reading(
        read_json_object(),
        now=timeutil.utcnow(),
        max_future=timedelta(seconds=config["SENSOR_MAX_FUTURE_SECONDS"]),
        max_age=timedelta(days=config["SENSOR_MAX_AGE_DAYS"]),
    )
    result = weight_service.record_measurement(
        g.current_device, reading, client_ip=request.remote_addr
    )
    return jsonify(status="accepted", record_id=result.record_id), 201
