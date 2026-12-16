"""Manager reports (manager only; read-only).

All periods are LOCAL dates in REPORT_TIMEZONE. Defaults to the last 7 days.

GET /api/v1/reports/summary?from=YYYY-MM-DD&to=YYYY-MM-DD
    per dish: eaten, prepared, refills, waste, minutes to refill level, plus
    rankings (most eaten, fastest to run out)
GET /api/v1/reports/hourly?from&to       busy times: totals per hour of the day
GET /api/v1/reports/daily?from&to        one entry per day (up to 93 days)
GET /api/v1/reports/monthly?from=YYYY-MM&to=YYYY-MM   one entry per month (up to 24)
GET /api/v1/reports/refills?from&to&limit&offset      refill history of every dish
GET /api/v1/reports/waste?from&to&limit&offset        food-loss history of every dish

All report endpoints share one stricter rate limit (REPORT_RATE_LIMIT, per client IP).
"""

from __future__ import annotations

from zoneinfo import ZoneInfo

from flask import Blueprint, Response, current_app, jsonify, request

from app import timeutil
from app.api.serializers import refill_history_json, report_json, waste_history_json
from app.constants import ROLE_MANAGER
from app.extensions import limiter
from app.schemas.common import read_paging
from app.schemas.report_schema import Period, parse_day_period, parse_month_period
from app.security.access import roles_required
from app.services import report_service
from app.services.report_service import ReportSettings

reports_bp = Blueprint("reports", __name__, url_prefix="/api/v1/reports")

_PAGING_PARAMS = ("limit", "offset")


def _zone() -> ZoneInfo:
    return ZoneInfo(current_app.config["REPORT_TIMEZONE"])


def _settings() -> ReportSettings:
    return ReportSettings(
        zone=_zone(), min_drop_g=current_app.config["CONSUMPTION_MIN_DROP_G"]
    )


def _day_period(*, paged: bool = False) -> Period:
    return parse_day_period(
        request.args,
        zone=_zone(),
        now_utc=timeutil.utcnow(),
        extra_params=_PAGING_PARAMS if paged else (),
    )


def _report(data: dict) -> Response:
    response = jsonify(report_json(data))
    response.headers["Cache-Control"] = "no-store"
    return response


def _rate() -> str:
    return current_app.config["REPORT_RATE_LIMIT"]


# ONE shared budget for all report endpoints (per client IP), not one per endpoint,
# because every report runs a heavy query.
_report_limit = limiter.shared_limit(_rate, scope="reports")


@reports_bp.get("/summary")
@roles_required(ROLE_MANAGER)
@_report_limit
def summary() -> Response:
    return _report(report_service.get_summary(_day_period(), _settings()))


@reports_bp.get("/hourly")
@roles_required(ROLE_MANAGER)
@_report_limit
def hourly() -> Response:
    return _report(report_service.get_hourly(_day_period(), _settings()))


@reports_bp.get("/daily")
@roles_required(ROLE_MANAGER)
@_report_limit
def daily() -> Response:
    return _report(report_service.get_daily(_day_period(), _settings()))


@reports_bp.get("/monthly")
@roles_required(ROLE_MANAGER)
@_report_limit
def monthly() -> Response:
    period = parse_month_period(request.args, zone=_zone(), now_utc=timeutil.utcnow())
    return _report(report_service.get_monthly(period, _settings()))


@reports_bp.get("/refills")
@roles_required(ROLE_MANAGER)
@_report_limit
def refills() -> Response:
    period = _day_period(paged=True)
    limit, offset = read_paging(request.args)
    page = report_service.list_refills(period, limit=limit, offset=offset)
    return _report(
        {
            "records": [refill_history_json(row) for row in page.items],
            "limit": limit,
            "offset": offset,
            "has_more": page.has_more,
        }
    )


@reports_bp.get("/waste")
@roles_required(ROLE_MANAGER)
@_report_limit
def waste() -> Response:
    period = _day_period(paged=True)
    limit, offset = read_paging(request.args)
    page = report_service.list_waste(period, limit=limit, offset=offset)
    return _report(
        {
            "records": [waste_history_json(row) for row in page.items],
            "limit": limit,
            "offset": offset,
            "has_more": page.has_more,
        }
    )
