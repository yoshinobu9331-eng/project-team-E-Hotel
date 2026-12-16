"""Validation for authentication requests."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from app.schemas.common import (
    read_string,
    require_object,
    unknown_field_errors,
    validation_error,
)

# Staff IDs: letters, digits, dot, underscore, hyphen. 3 to 50 characters.
LOGIN_ID_PATTERN = re.compile(r"[A-Za-z0-9._-]{3,50}")
PASSWORD_MAX_LENGTH = 128


@dataclass(frozen=True)
class LoginRequest:
    login_id: str
    password: str


def parse_login(payload: Any) -> LoginRequest:
    """Validate a login body: exactly ``login_id`` and ``password``.

    The ID pattern is checked before anything touches the database, and the
    password length is capped so nobody can make the server hash huge inputs.
    """
    data = require_object(payload)
    errors = unknown_field_errors(data, {"login_id", "password"})
    login_id = read_string(
        data,
        "login_id",
        errors,
        min_length=3,
        max_length=50,
        strip=True,
        pattern=LOGIN_ID_PATTERN,
    )
    password = read_string(
        data, "password", errors, min_length=1, max_length=PASSWORD_MAX_LENGTH
    )
    if errors or login_id is None or password is None:
        raise validation_error(errors)
    return LoginRequest(login_id=login_id, password=password)
