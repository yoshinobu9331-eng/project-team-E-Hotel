"""Liveness and readiness endpoints for monitoring.

Both are unauthenticated and return no internal detail.
"""

from __future__ import annotations

import logging

from flask import Blueprint, Response, jsonify

from app.exceptions import DatabaseUnavailableError
from app.extensions import limiter
from app.repositories.db import check_database
from app.security.access import public

logger = logging.getLogger(__name__)

health_bp = Blueprint("health", __name__)


@health_bp.get("/healthz")
@public
@limiter.exempt
def liveness() -> Response:
    """Is the process running? Does not touch the database."""
    return jsonify(status="ok")


@health_bp.get("/readyz")
@public
@limiter.limit("30 per minute")
def readiness() -> tuple[Response, int] | Response:
    """Can the app reach the database? 200 when ready, 503 otherwise."""
    try:
        check_database()
    except DatabaseUnavailableError:
        logger.error("Readiness check failed", exc_info=True)
        return jsonify(status="unavailable"), 503
    return jsonify(status="ready")
