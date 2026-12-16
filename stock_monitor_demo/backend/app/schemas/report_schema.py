"""Validation of the report period (``from`` / ``to`` query parameters).

Dates are LOCAL dates in the configured report time zone (for example Asia/Tokyo),
because "today" and "this month" mean the restaurant's day, not the UTC day. The
period is turned into a half-open UTC range [start_utc, end_utc) for the database.

Daily-style reports use ``from=YYYY-MM-DD&to=YYYY-MM-DD`` (both days included).
The monthly report uses ``from=YYYY-MM&to=YYYY-MM`` (both months included).
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from app.schemas.common import validation_error

MAX_DAYS = 93
MAX_MONTHS = 24
_EARLIEST_YEAR = 2020

_DAY = re.compile(r"(\d{4})-(\d{2})-(\d{2})", re.ASCII)
_MONTH = re.compile(r"(\d{4})-(\d{2})", re.ASCII)


@dataclass(frozen=True)
class Period:
    start_date: date  # first local day, included
    end_date: date  # last local day, included
    start_utc: datetime  # naive UTC, included
    end_utc: datetime  # naive UTC, excluded
    timezone: str

    @property
    def days(self) -> int:
        return (self.end_date - self.start_date).days + 1


def local_midnight_utc(day: date, zone: ZoneInfo) -> datetime:
    """The start of a local day as a naive UTC datetime."""
    return datetime.combine(day, time.min, tzinfo=zone).astimezone(timezone.utc).replace(tzinfo=None)


def _build(start: date, end: date, zone: ZoneInfo) -> Period:
    return Period(
        start_date=start,
        end_date=end,
        start_utc=local_midnight_utc(start, zone),
        end_utc=local_midnight_utc(end + timedelta(days=1), zone),
        timezone=zone.key,
    )


def _check_unknown(args: Mapping[str, str], allowed: Collection[str], errors: dict[str, str]) -> None:
    if any(name not in allowed for name in args):
        errors["query"] = "Contains parameters that are not allowed."


def _parse_day(raw: str, *, today: date) -> date | None:
    match = _DAY.fullmatch(raw)
    if not match:
        return None
    try:
        day = date(int(match[1]), int(match[2]), int(match[3]))
    except ValueError:
        return None
    if day.year < _EARLIEST_YEAR or day > today:
        return None
    return day


def _parse_month(raw: str, *, today: date) -> date | None:
    match = _MONTH.fullmatch(raw)
    if not match:
        return None
    try:
        first = date(int(match[1]), int(match[2]), 1)
    except ValueError:
        return None
    if first.year < _EARLIEST_YEAR or first > today.replace(day=1):
        return None
    return first


def parse_day_period(
    args: Mapping[str, str],
    *,
    zone: ZoneInfo,
    now_utc: datetime,
    max_days: int = MAX_DAYS,
    extra_params: Collection[str] = (),
) -> Period:
    """Read ``from`` and ``to`` (local dates). Defaults to the last 7 days, today included."""
    today = now_utc.replace(tzinfo=timezone.utc).astimezone(zone).date()
    errors: dict[str, str] = {}
    _check_unknown(args, {"from", "to", *extra_params}, errors)
    example = "Must be a date such as 2026-12-01 that is not in the future."

    end = today
    if "to" in args:
        parsed = _parse_day(args["to"], today=today)
        if parsed is None:
            errors["to"] = example
        else:
            end = parsed
    start = end - timedelta(days=6)
    if "from" in args:
        parsed = _parse_day(args["from"], today=today)
        if parsed is None:
            errors["from"] = example
        else:
            start = parsed
    if not errors:
        if start > end:
            errors["from"] = "Must not be after 'to'."
        elif (end - start).days + 1 > max_days:
            errors["from"] = f"The period must not be longer than {max_days} days."
    if errors:
        raise validation_error(errors)
    return _build(start, end, zone)


def parse_month_period(
    args: Mapping[str, str],
    *,
    zone: ZoneInfo,
    now_utc: datetime,
    max_months: int = MAX_MONTHS,
) -> Period:
    """Read ``from`` and ``to`` (months). Defaults to the last 6 months, this month included."""
    today = now_utc.replace(tzinfo=timezone.utc).astimezone(zone).date()
    errors: dict[str, str] = {}
    _check_unknown(args, {"from", "to"}, errors)
    example = "Must be a month such as 2026-12 that is not in the future."

    end_first = today.replace(day=1)
    if "to" in args:
        parsed = _parse_month(args["to"], today=today)
        if parsed is None:
            errors["to"] = example
        else:
            end_first = parsed
    start_first = _add_months(end_first, -5)
    if "from" in args:
        parsed = _parse_month(args["from"], today=today)
        if parsed is None:
            errors["from"] = example
        else:
            start_first = parsed
    if not errors:
        months = (end_first.year - start_first.year) * 12 + end_first.month - start_first.month + 1
        if months < 1:
            errors["from"] = "Must not be after 'to'."
        elif months > max_months:
            errors["from"] = f"The period must not be longer than {max_months} months."
    if errors:
        raise validation_error(errors)
    last_day = _add_months(end_first, 1) - timedelta(days=1)
    return _build(start_first, last_day, zone)


def _add_months(first_of_month: date, months: int) -> date:
    index = first_of_month.year * 12 + (first_of_month.month - 1) + months
    return date(index // 12, index % 12 + 1, 1)


def add_months(first_of_month: date, months: int) -> date:
    """The first day of the month ``months`` after (or before) the given month."""
    return _add_months(first_of_month, months)
