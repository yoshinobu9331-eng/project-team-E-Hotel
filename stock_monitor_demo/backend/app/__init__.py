"""Buffet food weight management backend (Flask application factory)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from dotenv import find_dotenv, load_dotenv
from flask import Flask
from werkzeug.middleware.proxy_fix import ProxyFix

from app.api.v1 import register_api
from app.config import get_config
from app.errors import register_error_handlers
from app.extensions import csrf, limiter
from app.health import health_bp
from app.web import web_bp
from app.hooks import register_request_hooks
from app.logging_config import configure_logging
from app.repositories.db import init_db
from app.security.access import register_access_control


def create_app(
    config_name: str | None = None,
    overrides: Mapping[str, Any] | None = None,
) -> Flask:
    """Create and configure the Flask application.

    Args:
        config_name: ``development``, ``testing`` or ``production``. When
            omitted, ``APP_ENV`` is used and the default is ``production``.
        overrides: Extra config values, intended for tests only.
    """
    if config_name != "testing":
        dotenv_path = find_dotenv(usecwd=True)
        if dotenv_path:
            # override=False: real environment variables always win over .env.
            load_dotenv(dotenv_path, override=False)

    config = get_config(config_name)

    flask_app = Flask(__name__)
    flask_app.config.from_object(config)
    if overrides:
        flask_app.config.update(overrides)

    configure_logging(flask_app)
    _apply_proxy_fix(flask_app)

    csrf.init_app(flask_app)
    limiter.init_app(flask_app)
    init_db(flask_app)

    register_request_hooks(flask_app)
    # Registered after CSRF and the rate limiter, so both run before it.
    register_access_control(flask_app)
    register_error_handlers(flask_app)
    flask_app.register_blueprint(health_bp)
    register_api(flask_app)
    flask_app.register_blueprint(web_bp)

    _warn_if_cookies_not_secure(flask_app)
    return flask_app


def _apply_proxy_fix(flask_app: Flask) -> None:
    """Trust X-Forwarded-For/Proto only from the configured number of proxies."""
    proxy_count = flask_app.config["TRUSTED_PROXY_COUNT"]
    if proxy_count > 0:
        flask_app.wsgi_app = ProxyFix(  # type: ignore[method-assign]
            flask_app.wsgi_app, x_for=proxy_count, x_proto=proxy_count
        )


def _warn_if_cookies_not_secure(flask_app: Flask) -> None:
    if flask_app.config["ENV_NAME"] == "production" and not flask_app.config[
        "SESSION_COOKIE_SECURE"
    ]:
        flask_app.logger.warning(
            "SESSION_COOKIE_SECURE is disabled: passwords, session cookies and "
            "device tokens are sent unencrypted. Enable HTTPS and set "
            "SESSION_COOKIE_SECURE=true as soon as possible."
        )
