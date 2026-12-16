"""Version 1 JSON API."""

from __future__ import annotations

from flask import Flask

from app.api.v1.auth import auth_bp
from app.api.v1.customers import customers_bp
from app.api.v1.dashboard import dashboard_bp
from app.api.v1.foods import foods_bp
from app.api.v1.reports import reports_bp
from app.api.v1.sensor import sensor_bp
from app.api.v1.waste import waste_bp
from app.extensions import csrf


def register_api(app: Flask) -> None:
    """Register every v1 blueprint."""
    # The sensor endpoint authenticates with device headers, never a cookie,
    # so CSRF (a cookie-based attack) does not apply to it.
    csrf.exempt(sensor_bp)

    app.register_blueprint(auth_bp)
    app.register_blueprint(sensor_bp)
    app.register_blueprint(foods_bp)
    app.register_blueprint(customers_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(waste_bp)
    app.register_blueprint(reports_bp)
