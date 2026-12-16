"""Application exceptions that the central error handlers turn into responses."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


class ApiError(Exception):
    """An expected, client-facing error.

    Raise it from the API or service layer. ``message`` must be safe to show
    to the client: never put internal details, SQL or secrets in it.
    """

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        headers: Mapping[str, str] | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.headers = dict(headers or {})
        # Safe, structured extra information, for example per-field validation errors.
        self.details = dict(details) if details else None


class DatabaseUnavailableError(Exception):
    """The database cannot be reached or the operation could not complete.

    The technical cause is chained (``__cause__``) and logged on the server.
    Clients only ever receive a generic HTTP 503.
    """
