"""Application logging.

Logs go to stderr, which systemd captures in the journal (so file permissions
are handled by the operating system). Every line carries the request ID.

Rules for everything that logs: never log passwords, tokens, secrets, request
bodies or full headers. Use ``%r`` when logging client-controlled text so
control characters cannot forge extra log lines.
"""

from __future__ import annotations

import logging

from flask import Flask, g, has_request_context


class RequestIdFilter(logging.Filter):
    """Add the current request ID (or ``-``) to every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = g.get("request_id", "-") if has_request_context() else "-"
        return True


def configure_logging(app: Flask) -> None:
    """Replace the app logger's handlers with one request-aware stream handler."""
    level = getattr(logging, app.config["LOG_LEVEL"], logging.INFO)

    handler = logging.StreamHandler()
    handler.addFilter(RequestIdFilter())
    handler.setFormatter(
        logging.Formatter(
            "%(asctime)s %(levelname)s [%(request_id)s] %(name)s: %(message)s"
        )
    )

    app.logger.handlers.clear()
    app.logger.addHandler(handler)
    app.logger.setLevel(level)
    # Let pytest's caplog see the records while testing; otherwise avoid
    # duplicate lines from the root logger.
    app.logger.propagate = bool(app.config.get("TESTING"))
