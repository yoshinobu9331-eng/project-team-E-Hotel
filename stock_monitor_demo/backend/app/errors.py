"""Centralized error handling.

Clients receive a short, fixed, safe message plus a request ID. Technical
details (stack traces, SQL errors, driver messages) go only to the server log,
where the same request ID lets an administrator find them.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from flask import Flask, Response, g, jsonify, request
from flask_wtf.csrf import CSRFError
from werkzeug.exceptions import HTTPException

from app.exceptions import ApiError, DatabaseUnavailableError

logger = logging.getLogger(__name__)

_CODES = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    413: "payload_too_large",
    415: "unsupported_media_type",
    429: "rate_limited",
}
_MESSAGES = {
    400: "The request was invalid.",
    401: "Authentication is required.",
    403: "You do not have permission to perform this action.",
    404: "The requested resource was not found.",
    405: "This method is not allowed for this resource.",
    413: "The request body is too large.",
    415: "Unsupported content type. Use application/json.",
    429: "Too many requests. Please try again later.",
}
_FORWARDED_HEADERS = {"allow", "retry-after", "www-authenticate"}


def _respond(
    status: int,
    code: str,
    message: str,
    headers: Mapping[str, str] | None = None,
    details: Mapping[str, Any] | None = None,
) -> Response:
    """Build a JSON error for /api/ paths and a plain-text error elsewhere."""
    if request.path.startswith("/api/"):
        error: dict[str, Any] = {
            "code": code,
            "message": message,
            "request_id": g.get("request_id"),
        }
        if details:
            error["details"] = dict(details)
        response = jsonify({"error": error})
        response.status_code = status
    else:
        response = Response(f"{message}\n", status=status, mimetype="text/plain")
    for name, value in (headers or {}).items():
        response.headers[name] = value
    return response


def _handle_api_error(exc: ApiError) -> Response:
    return _respond(exc.status, exc.code, exc.message, exc.headers, exc.details)


def _handle_csrf_error(exc: CSRFError) -> Response:
    # %r escapes control characters so a crafted path cannot forge log lines.
    logger.warning(
        "CSRF validation failed: %s %r from %s",
        request.method,
        request.path,
        request.remote_addr,
    )
    return _respond(
        400,
        "csrf_failed",
        "Security token missing or invalid. Reload the page and try again.",
    )


def _handle_database_unavailable(exc: DatabaseUnavailableError) -> Response:
    logger.error(
        "Database unavailable: %s %r", request.method, request.path, exc_info=exc
    )
    return _respond(
        503,
        "service_unavailable",
        "The service is temporarily unavailable. Please try again shortly.",
    )


def _handle_http_exception(exc: HTTPException) -> Response:
    status = exc.code or 500
    if status in (401, 403, 429):
        logger.warning(
            "HTTP %s: %s %r from %s",
            status,
            request.method,
            request.path,
            request.remote_addr,
        )
    elif status >= 500:
        logger.error("HTTP %s: %s %r", status, request.method, request.path)

    headers = {
        name: value
        for name, value in exc.get_headers()
        if name.lower() in _FORWARDED_HEADERS
    }
    default_message = (
        "An internal error occurred."
        if status >= 500
        else "The request could not be processed."
    )
    return _respond(
        status,
        _CODES.get(status, "http_error"),
        _MESSAGES.get(status, default_message),
        headers,
    )


def _handle_unexpected_error(exc: Exception) -> Response:
    logger.exception("Unhandled exception: %s %r", request.method, request.path)
    return _respond(500, "internal_error", "An internal error occurred.")


def register_error_handlers(app: Flask) -> None:
    """Register every error handler. The most specific handler wins."""
    app.register_error_handler(ApiError, _handle_api_error)
    app.register_error_handler(CSRFError, _handle_csrf_error)
    app.register_error_handler(DatabaseUnavailableError, _handle_database_unavailable)
    app.register_error_handler(HTTPException, _handle_http_exception)
    app.register_error_handler(Exception, _handle_unexpected_error)
