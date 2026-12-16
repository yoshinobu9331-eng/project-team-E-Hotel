"""Refills: the chef's new 100%, the amount added, and the history."""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal

import pytest
from helpers7 import field_errors, log_in
from test_sensor_api import headers as device_headers

from app.repositories import audit_repo

FOODS = "/api/v1/foods"
SENSOR = "/api/v1/sensor/weight"


@pytest.fixture
def chef(client, backend, phase7):
    log_in(client, backend, "chef")
    return client


@pytest.fixture
def dish(phase7):
    """A dish (100% = 4000 g) on a tray with tare 500 g and limit 20 000 g."""
    device_id = phase7.add_device("tray-pi-01", tray_tare_g="500", max_weight_g="20000")
    return phase7.add_food("Fried rice", "4000", device_id=device_id)


def minutes_ago(backend, minutes, seconds=0):
    return backend.clock.now - timedelta(minutes=minutes, seconds=seconds)


def refill_url(food_id):
    return f"{FOODS}/{food_id}/refills"


# ---- manual amount ------------------------------------------------------------------
def test_refill_with_a_typed_amount_sets_the_new_baseline(chef, backend, phase7, dish):
    response = chef.post(
        refill_url(dish), json={"baseline_weight_g": 2000, "amount_g": 1500, "note": "Evening"}
    )
    assert response.status_code == 201
    refill = response.get_json()["refill"]
    assert refill["amount_g"] == 1500.0
    assert refill["weight_before_g"] is None
    assert refill["baseline_weight_g"] == 2000.0

    assert phase7.foods[dish]["baseline"] == "2000.00"
    record = phase7.preparations[-1]
    assert (record["record_type"], record["note"]) == ("refill", "Evening")
    assert str(record["baseline_weight_g"]) == "2000.00"
    assert backend.audit.actions()[-1] == "food_refilled"
    details = json.loads(backend.audit.entries[-1]["details_json"])
    assert details["amount_source"] == "manual"
    assert Decimal(details["amount_g"]) == 1500
    assert Decimal(details["old_baseline_g"]) == 4000
    assert Decimal(details["new_baseline_g"]) == 2000


def test_typed_amount_is_used_even_when_the_sensor_is_silent(chef, phase7, dish):
    # no readings at all, yet a typed amount still works
    assert chef.post(refill_url(dish), json={"baseline_weight_g": 2000, "amount_g": 500}).status_code == 201


def test_each_refill_can_use_a_different_baseline(chef, phase7, dish):
    chef.post(refill_url(dish), json={"baseline_weight_g": 2000, "amount_g": 1000})
    chef.post(refill_url(dish), json={"baseline_weight_g": 3500, "amount_g": 2500})
    baselines = [str(p["baseline_weight_g"]) for p in phase7.preparations]
    assert baselines == ["2000.00", "3500.00"]
    assert phase7.foods[dish]["baseline"] == "3500.00"


# ---- amount worked out from the sensor ------------------------------------------------
def test_amount_is_worked_out_from_the_tray_sensor(chef, backend, phase7, dish):
    phase7.add_reading(dish, "1000", measured_at=minutes_ago(backend, 5))
    phase7.add_reading(dish, "3000", measured_at=minutes_ago(backend, 1))
    response = chef.post(refill_url(dish), json={"baseline_weight_g": 3500})
    assert response.status_code == 201
    refill = response.get_json()["refill"]
    assert refill["amount_g"] == 2000.0
    assert refill["weight_before_g"] == 1000.0
    assert backend.audit.entries[-1]["details_json"].endswith('"amount_source":"sensor"}')


def test_readings_before_the_previous_refill_are_not_counted(chef, backend, phase7, dish):
    phase7.add_reading(dish, "500", measured_at=minutes_ago(backend, 8))  # before last refill
    phase7.add_preparation(dish, recorded_at=minutes_ago(backend, 6))
    phase7.add_reading(dish, "1000", measured_at=minutes_ago(backend, 5))
    phase7.add_reading(dish, "3000", measured_at=minutes_ago(backend, 1))
    refill = chef.post(refill_url(dish), json={"baseline_weight_g": 3500}).get_json()["refill"]
    assert refill["amount_g"] == 2000.0  # not 2500


def test_only_the_lookback_window_is_considered(chef, backend, phase7, dish):
    phase7.add_reading(dish, "100", measured_at=minutes_ago(backend, 30))  # too old
    phase7.add_reading(dish, "1000", measured_at=minutes_ago(backend, 5))
    phase7.add_reading(dish, "3000", measured_at=minutes_ago(backend, 1))
    refill = chef.post(refill_url(dish), json={"baseline_weight_g": 3500}).get_json()["refill"]
    assert refill["amount_g"] == 2000.0


def test_lookback_window_comes_from_configuration(make_app, backend, phase7, dish):
    client = make_app(REFILL_LOOKBACK_MINUTES=60).test_client()
    log_in(client, backend, "chef")
    phase7.add_reading(dish, "100", measured_at=minutes_ago(backend, 30))
    phase7.add_reading(dish, "3000", measured_at=minutes_ago(backend, 1))
    refill = client.post(refill_url(dish), json={"baseline_weight_g": 3500}).get_json()["refill"]
    assert refill["amount_g"] == 2900.0


def test_stale_sensor_asks_for_a_typed_amount(chef, backend, phase7, dish):
    phase7.add_reading(dish, "1000", measured_at=minutes_ago(backend, 9))
    phase7.add_reading(dish, "3000", measured_at=minutes_ago(backend, 8))  # last seen 8 min ago
    response = chef.post(refill_url(dish), json={"baseline_weight_g": 3500})
    assert response.status_code == 422
    assert response.get_json()["error"]["code"] == "sensor_unavailable"
    assert len(phase7.preparations) == 0


def test_no_readings_asks_for_a_typed_amount(chef, dish):
    response = chef.post(refill_url(dish), json={"baseline_weight_g": 3500})
    assert response.status_code == 422
    assert response.get_json()["error"]["code"] == "sensor_unavailable"


def test_dish_without_a_tray_asks_for_a_typed_amount(chef, phase7):
    food_id = phase7.add_food("Soup", "3000")
    response = chef.post(refill_url(food_id), json={"baseline_weight_g": 3000})
    assert response.status_code == 422
    assert response.get_json()["error"]["code"] == "sensor_unavailable"
    assert chef.post(refill_url(food_id), json={"baseline_weight_g": 3000, "amount_g": 800}).status_code == 201


@pytest.mark.parametrize("readings", [["2000"], ["3000", "2000", "1000"], ["2000", "2000"]])
def test_no_weight_increase_is_reported(chef, backend, phase7, dish, readings):
    for index, net in enumerate(readings):  # all within the last two minutes: fresh
        phase7.add_reading(dish, net, measured_at=minutes_ago(backend, 0, 90 - index * 10))
    response = chef.post(refill_url(dish), json={"baseline_weight_g": 3500})
    assert response.status_code == 422
    assert response.get_json()["error"]["code"] == "no_increase_detected"
    assert phase7.foods[dish]["baseline"] == "4000"


# ---- limits, errors and atomicity ------------------------------------------------------
def test_baseline_must_fit_the_load_cell_limit(chef, phase7, dish):
    response = chef.post(refill_url(dish), json={"baseline_weight_g": 19600, "amount_g": 100})
    assert response.status_code == 422
    assert response.get_json()["error"]["code"] == "baseline_exceeds_device_limit"
    assert phase7.foods[dish]["baseline"] == "4000"
    assert phase7.preparations == []
    assert chef.post(refill_url(dish), json={"baseline_weight_g": 19500, "amount_g": 100}).status_code == 201


def test_unknown_or_deleted_dish_is_404(chef, phase7):
    gone = phase7.add_food("Old", "1000", deleted=True)
    for food_id in (999, gone):
        response = chef.post(refill_url(food_id), json={"baseline_weight_g": 100, "amount_g": 50})
        assert response.status_code == 404


def test_failed_audit_write_undoes_the_refill_and_the_baseline(chef, phase7, dish, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("audit table unavailable")

    monkeypatch.setattr(audit_repo, "insert_audit_log", broken)
    response = chef.post(refill_url(dish), json={"baseline_weight_g": 2000, "amount_g": 500})
    assert response.status_code == 500
    assert phase7.foods[dish]["baseline"] == "4000"
    assert phase7.preparations == []


@pytest.mark.parametrize(
    ("payload", "bad_field"),
    [
        ({}, "baseline_weight_g"),
        ({"baseline_weight_g": 0}, "baseline_weight_g"),
        ({"baseline_weight_g": -1}, "baseline_weight_g"),
        ({"baseline_weight_g": "2000"}, "baseline_weight_g"),
        ({"baseline_weight_g": 100001}, "baseline_weight_g"),
        ({"baseline_weight_g": 2000, "amount_g": 0}, "amount_g"),
        ({"baseline_weight_g": 2000, "amount_g": -5}, "amount_g"),
        ({"baseline_weight_g": 2000, "amount_g": "5"}, "amount_g"),
        ({"baseline_weight_g": 2000, "amount_g": True}, "amount_g"),
        ({"baseline_weight_g": 2000, "note": "x" * 256}, "note"),
        ({"baseline_weight_g": 2000, "note": "a\nb"}, "note"),
        ({"baseline_weight_g": 2000, "note": 5}, "note"),
        ({"baseline_weight_g": 2000, "recorded_by": 1}, "body"),
    ],
)
def test_invalid_refill_is_a_400_naming_the_field(chef, phase7, dish, payload, bad_field):
    assert bad_field in field_errors(chef.post(refill_url(dish), json=payload))
    assert phase7.preparations == []


def test_blank_note_is_stored_as_nothing(chef, phase7, dish):
    chef.post(refill_url(dish), json={"baseline_weight_g": 2000, "amount_g": 500, "note": "   "})
    assert phase7.preparations[-1]["note"] is None


def test_nan_amount_is_rejected(chef, dish):
    response = chef.post(
        refill_url(dish),
        data='{"baseline_weight_g": 2000, "amount_g": NaN}',
        content_type="application/json",
    )
    assert "amount_g" in field_errors(response)


# ---- the whole chain: sensor -> percent -> refill -> new percent -------------------------
def test_new_baseline_changes_the_percent_of_later_readings(chef, backend, phase7):
    # The Pi's default fake credentials are tray-pi-01 / "t" * 43.
    phase7.add_device("tray-pi-01", tray_tare_g="500", max_weight_g="20000")
    created = chef.post(
        FOODS, json={"name": "Fried rice", "baseline_weight_g": 4000, "device_code": "tray-pi-01"}
    ).get_json()["food"]
    food_url = f"{FOODS}/{created['id']}"

    def send(sequence, gross):
        response = chef.post(
            SENSOR,
            json={
                "sequence": sequence,
                "measured_at": backend.clock.now.isoformat() + "Z",
                "gross_weight_g": gross,
            },
            headers=device_headers(),
        )
        assert response.status_code == 201, response.get_data(as_text=True)

    send(1, 2500)  # 2000 g of food = 50% of 4000
    food = chef.get(food_url).get_json()["food"]
    assert (food["remaining_percent"], food["status"]) == (50.0, "low")

    # The chef refills and decides that 2000 g is now the full (100%) amount.
    assert chef.post(
        f"{food_url}/refills", json={"baseline_weight_g": 2000, "amount_g": 1500}
    ).status_code == 201
    food = chef.get(food_url).get_json()["food"]
    assert (food["remaining_percent"], food["status"]) == (100.0, "normal")

    send(2, 1100)  # 600 g of food = 30% of the new 2000 g
    food = chef.get(food_url).get_json()["food"]
    assert (food["remaining_percent"], food["status"], food["alert"]) == (30.0, "refill_required", True)
    # The stored measurement used the baseline that applied at that moment.
    assert str(phase7.weights[-1]["remaining_percent"]) == "30.00"


# ---- refill history ----------------------------------------------------------------------
def test_history_lists_everything_newest_first(chef, backend, phase7):
    phase7.add_device("tray-pi-01")
    created = chef.post(
        FOODS, json={"name": "Soup", "baseline_weight_g": 3000, "device_code": "tray-pi-01"}
    ).get_json()["food"]
    url = refill_url(created["id"])
    backend.clock.advance(minutes=1)
    chef.post(url, json={"baseline_weight_g": 2000, "amount_g": 1000, "note": "first"})
    backend.clock.advance(minutes=1)
    chef.post(url, json={"baseline_weight_g": 2500, "amount_g": 1500, "note": "second"})

    body = chef.get(url).get_json()
    assert [r["type"] for r in body["records"]] == ["refill", "refill", "initial"]
    assert [r["note"] for r in body["records"]] == ["second", "first", None]
    assert [r["baseline_weight_g"] for r in body["records"]] == [2500.0, 2000.0, 3000.0]
    assert body["records"][0]["recorded_by"] == "chef01"
    assert body["records"][0]["recorded_at"] == "2026-11-29T12:02:00.000Z"
    assert body["has_more"] is False


def test_history_paging(chef, backend, phase7, dish):
    for _ in range(3):
        backend.clock.advance(minutes=1)
        chef.post(refill_url(dish), json={"baseline_weight_g": 2000, "amount_g": 100})
    first = chef.get(refill_url(dish) + "?limit=2").get_json()
    assert (len(first["records"]), first["has_more"]) == (2, True)
    rest = chef.get(refill_url(dish) + "?limit=2&offset=2").get_json()
    assert (len(rest["records"]), rest["has_more"], rest["offset"]) == (1, False, 2)


@pytest.mark.parametrize("query", ["limit=0", "limit=201", "limit=abc", "limit=-1", "offset=-1", "offset=1000001", "limit=1.5"])
def test_history_paging_is_validated(chef, dish, query):
    assert field_errors(chef.get(f"{refill_url(dish)}?{query}"))


def test_history_of_unknown_dish_is_404(chef):
    assert chef.get(refill_url(999)).status_code == 404
