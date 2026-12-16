"""Small validation helpers shared by the schemas.

Validators collect every problem into a ``fields`` dictionary and raise one
``ApiError`` (HTTP 400, code ``validation_error``). Error messages are fixed
text: they never echo client input back.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Collection, Mapping
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.exceptions import ApiError

HARD_MAX_WEIGHT_G = 100_000
_CENT = Decimal("0.01")
# Characters that cannot be displayed safely: control characters, unassigned or
# private-use code points, line/paragraph separators, and the bidirectional
# overrides that can make text appear reversed (a spoofing trick).
_BIDI_CONTROLS = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
_FORBIDDEN_CATEGORIES = frozenset({"Cc", "Cs", "Co", "Cn", "Zl", "Zp"})


def validation_error(fields: Mapping[str, str]) -> ApiError:
    """Build the standard HTTP 400 validation error."""
    return ApiError(
        400,
        "validation_error",
        "The request data is invalid.",
        details={"fields": dict(fields)},
    )


def require_object(payload: Any) -> Mapping[str, Any]:
    """The JSON body must be an object such as {"a": 1}, not a list or a value."""
    if not isinstance(payload, dict):
        raise validation_error({"body": "Must be a JSON object."})
    return payload


def unknown_field_errors(
    payload: Mapping[str, Any], allowed: Collection[str]
) -> dict[str, str]:
    """Reject unexpected fields without echoing their (client-chosen) names."""
    if any(name not in allowed for name in payload):
        return {"body": "Contains fields that are not allowed."}
    return {}


def read_string(
    payload: Mapping[str, Any],
    name: str,
    errors: dict[str, str],
    *,
    min_length: int,
    max_length: int,
    strip: bool = False,
    pattern: re.Pattern[str] | None = None,
) -> str | None:
    """Read a required string field. Adds to ``errors`` and returns None on failure."""
    value = payload.get(name)
    if value is None:
        errors[name] = "This field is required."
        return None
    if not isinstance(value, str):
        errors[name] = "Must be a string."
        return None
    if strip:
        value = value.strip()
    if not min_length <= len(value) <= max_length:
        errors[name] = f"Must be between {min_length} and {max_length} characters."
        return None
    try:
        # JSON can carry lone surrogates that cannot be stored or hashed.
        value.encode("utf-8")
    except UnicodeEncodeError:
        errors[name] = "Contains characters that are not allowed."
        return None
    if pattern is not None and not pattern.fullmatch(value):
        errors[name] = "Contains characters that are not allowed."
        return None
    return value


def has_unsafe_characters(text: str) -> bool:
    """True when ``text`` contains control, private-use or bidi-override characters."""
    return any(
        char in _BIDI_CONTROLS or unicodedata.category(char) in _FORBIDDEN_CATEGORIES
        for char in text
    )


def read_display_text(
    payload: Mapping[str, Any],
    name: str,
    errors: dict[str, str],
    *,
    min_length: int,
    max_length: int,
    required: bool = True,
) -> str | None:
    """Read free text that will be shown to staff (a dish name, a note).

    Surrounding spaces are removed, the text is normalized to Unicode NFC (so
    the same word typed two ways is one word), and unsafe characters are
    refused. When ``required`` is False, a missing or blank value gives None.
    """
    raw = payload.get(name)
    if not required and (raw is None or (isinstance(raw, str) and raw.strip() == "")):
        return None
    value = read_string(
        payload, name, errors, min_length=min_length, max_length=max_length, strip=True
    )
    if value is None:
        return None
    value = unicodedata.normalize("NFC", value)
    if len(value) > max_length:
        errors[name] = f"Must be between {min_length} and {max_length} characters."
        return None
    if has_unsafe_characters(value):
        errors[name] = "Contains characters that are not allowed."
        return None
    return value


def read_decimal(
    payload: Mapping[str, Any],
    name: str,
    errors: dict[str, str],
    *,
    low: int,
    high: int,
    low_inclusive: bool = False,
    required: bool = True,
) -> Decimal | None:
    """Read a JSON number (not a string, not a boolean) within a range.

    Rejects NaN and Infinity (Python's JSON parser accepts them) and rounds to
    0.01. Adds to ``errors`` and returns None when invalid.
    """
    value = payload.get(name)
    if value is None:
        if required:
            errors[name] = "This field is required."
        return None
    range_text = (
        f"Must be a number {'at least' if low_inclusive else 'greater than'} {low} "
        f"and at most {high}."
    )
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        errors[name] = "Must be a number."
        return None
    if isinstance(value, float) and not math.isfinite(value):
        errors[name] = "Must be a finite number."
        return None
    if value > high or (value < low if low_inclusive else value <= low):
        errors[name] = range_text
        return None
    result = Decimal(str(value)).quantize(_CENT, ROUND_HALF_UP)
    if result > high or (result < low if low_inclusive else result <= low):
        errors[name] = range_text
        return None
    return result


def read_grams(
    payload: Mapping[str, Any],
    name: str,
    errors: dict[str, str],
    *,
    required: bool = True,
) -> Decimal | None:
    """A positive weight in grams, at most 100000."""
    return read_decimal(
        payload, name, errors, low=0, high=HARD_MAX_WEIGHT_G, required=required
    )


def read_utc_datetime(
    payload: Mapping[str, Any],
    name: str,
    errors: dict[str, str],
    *,
    earliest: datetime,
    latest: datetime,
) -> datetime | None:
    """Read an optional ISO 8601 time WITH a time zone; returns naive UTC.

    A missing value gives None. Times outside ``earliest``..``latest`` are refused.
    """
    value = payload.get(name)
    if value is None:
        return None
    example = "Must be an ISO 8601 time with a time zone, for example 2026-12-01T18:30:00+09:00."
    if not isinstance(value, str) or len(value) > 40:
        errors[name] = example
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        errors[name] = example
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        errors[name] = example
        return None
    try:
        utc_time = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    except (OverflowError, ValueError):
        errors[name] = example
        return None
    if not earliest <= utc_time <= latest:
        errors[name] = "Is outside the allowed time range."
        return None
    return utc_time


_DIGITS = re.compile(r"\d{1,6}")


def read_paging(args: Mapping[str, str], *, default_limit: int = 50) -> tuple[int, int]:
    """Read ``limit`` (1-200) and ``offset`` (0-100000) from a query string."""
    errors: dict[str, str] = {}
    limit = default_limit
    offset = 0
    if "limit" in args:
        raw = args["limit"]
        if _DIGITS.fullmatch(raw) and 1 <= int(raw) <= 200:
            limit = int(raw)
        else:
            errors["limit"] = "Must be a whole number between 1 and 200."
    if "offset" in args:
        raw = args["offset"]
        if _DIGITS.fullmatch(raw) and int(raw) <= 100_000:
            offset = int(raw)
        else:
            errors["offset"] = "Must be a whole number between 0 and 100000."
    if errors:
        raise validation_error(errors)
    return limit, offset
