"""The manager report endpoints (access, parameters, wiring, limits)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from helpers7 import field_errors, log_in

from app.repositories import report_repo
from app.repositories.report_repo import (
    ConsumptionRow,
    CustomerBucketRow,
    CycleRow,
    FoodName,
    PreparationBucketRow,
    PreparationFoodRow,
    RefillHistoryRow,
    WasteBucketRow,
    WasteFoodRow,
    WasteHistoryRow,
)

BASE = "/api/v1/reports"
ALL_PATHS = ["summary", "hourly", "daily", "monthly", "refills", "waste"]
# "now" in the tests is 2026-11-29 12:00 UTC, which is 21:00 in Tokyo.
DEFAULT_START = datetime(2026, 11, 22, 15, 0)
DEFAULT_END = datetime(2026, 11, 29, 15, 0)


@pytest.fixture
def reports(phase7, monkeypatch):
    """Stand in for report_repo: record every call and return the rows set by the test."""
    data = SimpleNamespace(
        calls=[], foods=[], consumption=[], prep_bucket=[], prep_food=[], waste_bucket=[],
        waste_food=[], customers=[], cycles=[], refills=[], waste=[],
    )

    def returning(name, attribute, paged=False):
        def fake(connection, *args):
            data.calls.append((name, *args))
            rows = list(getattr(data, attribute))
            if paged:
                limit, offset = args[-2:]
                return rows[offset : offset + limit]
            return rows

        monkeypatch.setattr(report_repo, name, fake)

    returning("list_foods", "foods")
    returning("consumption_by_bucket", "consumption")
    returning("preparation_by_bucket", "prep_bucket")
    returning("preparation_by_food", "prep_food")
    returning("waste_by_bucket", "waste_bucket")
    returning("waste_by_food", "waste_food")
    returning("customers_by_bucket", "customers")
    returning("run_out_cycles", "cycles")
    returning("list_preparations", "refills", paged=True)
    returning("list_waste", "waste", paged=True)
    return data


@pytest.fixture
def manager(client, backend, reports):
    log_in(client, backend, "manager")
    return client


# ---- access ---------------------------------------------------------------------------------
@pytest.mark.parametrize("path", ALL_PATHS)
def test_anonymous_users_are_refused(client, reports, path):
    assert client.get(f"{BASE}/{path}").status_code == 401
    assert reports.calls == []


@pytest.mark.parametrize("path", ALL_PATHS)
def test_the_chef_may_not_read_reports(client, backend, reports, path):
    log_in(client, backend, "chef")
    response = client.get(f"{BASE}/{path}")
    assert response.status_code == 403
    assert reports.calls == []


@pytest.mark.parametrize("path", ALL_PATHS)
def test_the_manager_may_read_every_report(manager, path):
    response = manager.get(f"{BASE}/{path}")
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("path", ALL_PATHS)
def test_reports_are_read_only(manager, path):
    assert manager.post(f"{BASE}/{path}", json={}).status_code == 405
    assert manager.delete(f"{BASE}/{path}").status_code == 405


# ---- wiring and parameters ----------------------------------------------------------------------
def test_default_period_and_noise_setting_reach_the_database_layer(manager, reports):
    manager.get(f"{BASE}/summary")
    calls = {call[0]: call[1:] for call in reports.calls}
    assert calls["consumption_by_bucket"] == (DEFAULT_START, DEFAULT_END, Decimal("2"))
    assert calls["preparation_by_food"] == (DEFAULT_START, DEFAULT_END)
    assert calls["waste_by_food"] == (DEFAULT_START, DEFAULT_END)
    assert calls["run_out_cycles"] == (DEFAULT_START, DEFAULT_END)


def test_explicit_dates_are_local_tokyo_days(manager, reports):
    manager.get(f"{BASE}/daily?from=2026-11-01&to=2026-11-03")
    call = next(c for c in reports.calls if c[0] == "consumption_by_bucket")
    assert call[1:3] == (datetime(2026, 10, 31, 15, 0), datetime(2026, 11, 3, 15, 0))


def test_monthly_covers_whole_months(manager, reports):
    manager.get(f"{BASE}/monthly?from=2026-10&to=2026-11")
    call = next(c for c in reports.calls if c[0] == "consumption_by_bucket")
    assert call[1:3] == (datetime(2026, 9, 30, 15, 0), datetime(2026, 11, 30, 15, 0))


def test_timezone_and_noise_settings_can_be_changed(client, backend, make_app, phase7, reports):
    app = make_app(REPORT_TIMEZONE="UTC", CONSUMPTION_MIN_DROP_G=Decimal("7.5"))
    client = app.test_client()
    log_in(client, backend, "manager")
    body = client.get(f"{BASE}/summary").get_json()
    call = next(c for c in reports.calls if c[0] == "consumption_by_bucket")
    assert call[1:] == (datetime(2026, 11, 23, 0, 0), datetime(2026, 11, 30, 0, 0), Decimal("7.5"))
    assert body["period"]["timezone"] == "UTC"


@pytest.mark.parametrize(
    ("path", "query", "bad_field"),
    [
        ("summary", "from=nonsense", "from"),
        ("summary", "to=2026-12-31", "to"),
        ("summary", "from=2026-11-10&to=2026-11-01", "from"),
        ("summary", "from=2026-01-01&to=2026-11-29", "from"),
        ("summary", "evil=1", "query"),
        ("hourly", "from=2026-02-30", "from"),
        ("daily", "from=2026-11-01&to=2026-10-01", "from"),
        ("daily", "limit=5", "query"),
        ("monthly", "from=2026-11-01", "from"),
        ("monthly", "to=2027-01", "to"),
        ("monthly", "from=2020-01&to=2026-11", "from"),
        ("refills", "from=bad", "from"),
        ("waste", "evil=1", "query"),
    ],
)
def test_bad_parameters_are_rejected_before_any_query(manager, reports, path, query, bad_field):
    response = manager.get(f"{BASE}/{path}?{query}")
    assert bad_field in field_errors(response)
    assert reports.calls == []


@pytest.mark.parametrize("path", ["refills", "waste"])
@pytest.mark.parametrize("query", ["limit=0", "limit=201", "limit=x", "offset=-1", "offset=100001"])
def test_bad_paging_is_rejected(manager, reports, path, query):
    assert manager.get(f"{BASE}/{path}?{query}").status_code == 400
    assert reports.calls == []


# ---- bodies ------------------------------------------------------------------------------------------
def test_summary_body(manager, reports):
    reports.foods = [FoodName(1, "Fried rice", False), FoodName(2, "Old", True)]
    reports.consumption = [ConsumptionRow(1, datetime(2026, 11, 25, 3, 0), Decimal("750.5"))]
    reports.prep_food = [
        PreparationFoodRow(1, "initial", 1, Decimal("4000")),
        PreparationFoodRow(1, "refill", 1, Decimal("1000")),
    ]
    reports.waste_food = [WasteFoodRow(1, 1, Decimal("200"), Decimal("100"))]
    reports.cycles = [CycleRow(1, datetime(2026, 11, 25, 1, 0), datetime(2026, 11, 25, 2, 30))]

    body = manager.get(f"{BASE}/summary").get_json()
    assert body["period"] == {"from": "2026-11-23", "to": "2026-11-29", "days": 7, "timezone": "Asia/Tokyo"}
    assert [f["name"] for f in body["foods"]] == ["Fried rice"]  # "Old" has no history
    rice = body["foods"][0]
    assert rice["consumed_g"] == 750.5 and rice["prepared_g"] == 5000.0
    assert rice["discarded_percent_of_prepared"] == 2.0
    assert rice["average_minutes_to_refill_level"] == 90.0
    assert body["rankings"]["most_eaten"][0]["name"] == "Fried rice"
    assert body["totals"]["refill_count"] == 1


def test_daily_body_has_one_entry_per_day(manager, reports):
    reports.customers = [CustomerBucketRow(datetime(2026, 11, 25, 3, 0), 12, 15)]
    body = manager.get(f"{BASE}/daily").get_json()
    assert [d["date"] for d in body["days"]] == [f"2026-11-{n}" for n in range(23, 30)]
    assert next(d for d in body["days"] if d["date"] == "2026-11-25")["customers_arrived"] == 12


def test_monthly_body_has_one_entry_per_month(manager, reports):
    body = manager.get(f"{BASE}/monthly").get_json()
    assert [m["month"] for m in body["months"]] == [
        "2026-06", "2026-07", "2026-08", "2026-09", "2026-10", "2026-11"
    ]


def test_hourly_body_has_24_hours(manager, reports):
    reports.consumption = [ConsumptionRow(1, datetime(2026, 11, 25, 3, 0), Decimal("10"))]
    body = manager.get(f"{BASE}/hourly").get_json()
    assert len(body["hours"]) == 24 and body["busiest_hour_by_consumption"] == 12


def history_rows(count):
    return [
        RefillHistoryRow(
            id=n, food_id=1, food_name="Fried rice", record_type="refill", amount_g=Decimal("100.5"),
            weight_before_g=None, baseline_weight_g=Decimal("2000"), note=None,
            recorded_by="chef01", recorded_at=datetime(2026, 11, 28, 10, n),
        )
        for n in range(count)
    ]


def test_refill_history_pages_and_reports_more(manager, reports):
    reports.refills = history_rows(5)
    body = manager.get(f"{BASE}/refills?limit=2").get_json()
    assert [r["id"] for r in body["records"]] == [0, 1]
    assert body["has_more"] is True and (body["limit"], body["offset"]) == (2, 0)
    call = next(c for c in reports.calls if c[0] == "list_preparations")
    assert call[3:] == (3, 0)  # one extra row is requested to learn whether there is a next page

    last = manager.get(f"{BASE}/refills?limit=2&offset=4").get_json()
    assert [r["id"] for r in last["records"]] == [4] and last["has_more"] is False
    first = body["records"][0]
    assert first["food_name"] == "Fried rice" and first["type"] == "refill" and first["amount_g"] == 100.5
    assert first["recorded_at"] == "2026-11-28T10:00:00.000Z" and first["recorded_by"] == "chef01"


def test_waste_history_body(manager, reports):
    reports.waste = [
        WasteHistoryRow(
            id=7, food_id=1, food_name="Fried rice", leftover_g=Decimal("800"), discarded_g=Decimal("300"),
            reason="expired", note="hot", recorded_by="chef01", recorded_at=datetime(2026, 11, 28, 14, 0),
        )
    ]
    body = manager.get(f"{BASE}/waste").get_json()
    assert body["records"] == [
        {
            "id": 7, "food_id": 1, "food_name": "Fried rice", "leftover_weight_g": 800.0,
            "discarded_weight_g": 300.0, "reason": "expired", "note": "hot", "recorded_by": "chef01",
            "recorded_at": "2026-11-28T14:00:00.000Z",
        }
    ]
    assert body["has_more"] is False


def test_empty_reports_are_valid(manager):
    for path in ALL_PATHS:
        assert manager.get(f"{BASE}/{path}").status_code == 200


# ---- failure and abuse ---------------------------------------------------------------------------------------
def test_a_database_outage_is_a_safe_503(manager, monkeypatch):
    from app.exceptions import DatabaseUnavailableError

    def down(*args, **kwargs):
        raise DatabaseUnavailableError()

    monkeypatch.setattr(report_repo, "consumption_by_bucket", down)
    response = manager.get(f"{BASE}/daily")
    assert response.status_code == 503
    assert "Traceback" not in response.get_data(as_text=True)


def test_reports_have_their_own_stricter_rate_limit(backend, make_app, phase7, reports):
    app = make_app(REPORT_RATE_LIMIT="2 per minute")
    client = app.test_client()
    log_in(client, backend, "manager")
    assert client.get(f"{BASE}/daily").status_code == 200
    assert client.get(f"{BASE}/hourly").status_code == 200
    blocked = client.get(f"{BASE}/summary")
    assert blocked.status_code == 429
    assert client.get("/api/v1/dashboard").status_code == 200  # other endpoints are unaffected
