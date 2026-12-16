"""The live dashboard polled by the chef and manager screens."""

from __future__ import annotations

from datetime import timedelta

import pytest
from helpers7 import log_in

DASHBOARD = "/api/v1/dashboard"


def seconds_ago(backend, seconds):
    return backend.clock.now - timedelta(seconds=seconds)


@pytest.fixture
def populated(backend, phase7):
    """Four dishes: low, refill required, normal-but-offline, and no device at all."""
    ids = {}
    for code, name, baseline, net, age in (
        ("tray-pi-01", "Fried rice", "4000", "1500", 20),  # 37.5 %  -> low
        ("tray-pi-02", "Curry", "2000", "500", 20),  # 25 %    -> refill required
        ("tray-pi-03", "Salad", "1000", "900", 900),  # 90 %    -> normal, device offline
    ):
        device = phase7.add_device(code, code.ljust(43, "x"), tray_tare_g="500")
        food = phase7.add_food(name, baseline, device_id=device)
        phase7.add_reading(food, net, measured_at=seconds_ago(backend, age))
        ids[name] = food
    ids["Soup"] = phase7.add_food("Soup", "1000")  # no tray -> no data
    return ids


# ---- access -------------------------------------------------------------------------------
def test_anonymous_users_are_refused(client, phase7):
    assert client.get(DASHBOARD).status_code == 401


@pytest.mark.parametrize("role", ["chef", "manager"])
def test_chef_and_manager_can_both_read_it(client, backend, phase7, role):
    log_in(client, backend, role)
    response = client.get(DASHBOARD)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"


def test_only_get_is_allowed(client, backend, phase7):
    log_in(client, backend, "chef")
    assert client.post(DASHBOARD, json={}).status_code == 405


# ---- content ------------------------------------------------------------------------------
def test_empty_system(client, backend, phase7):
    log_in(client, backend, "chef")
    body = client.get(DASHBOARD).get_json()
    assert body["foods"] == [] and body["alerts"] == [] and body["reservations"] == []
    assert body["summary"] == {
        "foods_total": 0,
        "status_counts": {"normal": 0, "low": 0, "refill_required": 0, "no_data": 0},
        "devices_offline": 0,
    }
    assert body["customers"]["current_count"] == 0
    assert body["server_time"] == "2026-11-29T12:00:00.000Z"


def test_statuses_alerts_and_offline_devices(client, backend, populated):
    log_in(client, backend, "chef")
    body = client.get(DASHBOARD).get_json()

    by_name = {food["name"]: food for food in body["foods"]}
    assert by_name["Fried rice"]["status"] == "low"
    assert by_name["Curry"]["status"] == "refill_required" and by_name["Curry"]["alert"] is True
    assert by_name["Salad"]["status"] == "normal"
    assert by_name["Soup"]["status"] == "no_data" and by_name["Soup"]["device"] is None

    assert body["alerts"] == [
        {"food_id": populated["Curry"], "name": "Curry", "remaining_percent": 25.0}
    ]
    assert body["summary"] == {
        "foods_total": 4,
        "status_counts": {"normal": 1, "low": 1, "refill_required": 1, "no_data": 1},
        "devices_offline": 1,
    }
    assert by_name["Salad"]["device"]["online"] is False
    assert by_name["Curry"]["device"]["online"] is True


def test_headcount_and_reservations_are_included(client, backend, phase7):
    log_in(client, backend, "chef")
    client.post("/api/v1/customers/walk-ins", json={"party_size": 3})
    client.post("/api/v1/reservations", json={"party_size": 4, "reference_label": "Mr Aung"})
    body = client.get(DASHBOARD).get_json()
    assert (body["customers"]["current_count"], body["customers"]["expected_count"]) == (3, 4)
    assert [r["reference_label"] for r in body["reservations"]] == ["Mr Aung"]


def test_the_alert_clears_after_a_refill(client, backend, populated):
    log_in(client, backend, "chef")
    assert len(client.get(DASHBOARD).get_json()["alerts"]) == 1
    refill = client.post(
        f"/api/v1/foods/{populated['Curry']}/refills",
        json={"baseline_weight_g": 500, "amount_g": 300},
    )
    assert refill.status_code == 201
    body = client.get(DASHBOARD).get_json()
    assert body["alerts"] == []
    assert body["summary"]["status_counts"]["refill_required"] == 0


def test_deleted_dishes_disappear(client, backend, populated):
    log_in(client, backend, "chef")
    assert client.delete(f"/api/v1/foods/{populated['Curry']}").status_code == 200
    body = client.get(DASHBOARD).get_json()
    assert "Curry" not in [food["name"] for food in body["foods"]]
    assert body["alerts"] == []


def test_a_database_outage_is_a_safe_503(client, backend, phase7, monkeypatch):
    from app.exceptions import DatabaseUnavailableError
    from app.repositories import food_repo

    log_in(client, backend, "chef")

    def down(*args, **kwargs):
        raise DatabaseUnavailableError()

    monkeypatch.setattr(food_repo, "list_active_views", down)
    response = client.get(DASHBOARD)
    assert response.status_code == 503
    assert "Traceback" not in response.get_data(as_text=True)
