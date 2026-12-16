"""Helpers shared by API blueprints."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from flask import request

from app.schemas.common import require_object


def read_json_object() -> Mapping[str, Any]:
    """Parse the request body as a JSON object.

    Flask answers HTTP 415 for a wrong content type and HTTP 400 for broken
    JSON; ``require_object`` rejects arrays and bare values with HTTP 400.
    """
    return require_object(request.get_json())
