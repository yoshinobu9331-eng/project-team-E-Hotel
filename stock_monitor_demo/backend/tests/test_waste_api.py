"""Recording food loss (leftover and discarded food)."""

from __future__ import annotations

import json
from decimal import Decimal

import pytest
from helpers7 import field_errors, log_in

from app.repositories import audit_repo

WASTE = "/api/v1/waste"


@pytest.fixture
def staff(client, backend, phase7):
    log_in(client, backend, "chef")
    return client


@pytest.fixture
def dish(phase7):
    return phase7.add_food("Fried rice", "4000")


def good(food_id, **extra):
    return {"food_id": food_id, "leftover_weight_g": 800, "discarded_weight_g": 300, **extra}


# ---- access ----------------------------------------------------------------------------
def test_anonymous_users_are_refused(client, phase7, dish):
    assert client.post(WASTE, json=good(dish)).status_code == 401
    assert phase7.wastes == []


@pytest.mark.parametrize("role", ["chef", "manager"])
def test_chef_and_manager_can_both_record_waste(client, backend, phase7, dish, role):
    user_id = log_in(client, backend, role)
    response = client.post(WASTE, json=good(dish))
    assert response.status_code == 201
    assert phase7.wastes[0]["recorded_by"] == user_id


# ---- what is stored -----------------------------------------------------------------------
def test_record_is_stored_and_returned(staff, backend, phase7, dish):
    response = staff.post(WASTE, json=good(dish, reason="expired", note="Left out too long"))
    assert response.status_code == 201
    body = response.get_json()["waste"]
    assert body == {
        "id": 1,
        "food_id": dish,
        "leftover_weight_g": 800.0,
        "discarded_weight_g": 300.0,
        "reason": "expired",
        "recorded_at": "2026-11-29T12:00:00.000Z",
    }
    stored = phase7.wastes[0]
    assert stored["leftover_weight_g"] == Decimal("800.00")
    assert stored["discarded_weight_g"] == Decimal("300.00")
    assert stored["note"] == "Left out too long"
    assert stored["recorded_at"] == backend.clock.now


def test_reason_defaults_to_end_of_service(staff, phase7, dish):
    staff.post(WASTE, json=good(dish))
    assert phase7.wastes[0]["reason"] == "end_of_service"


@pytest.mark.parametrize("reason", ["end_of_service", "expired", "spoiled", "other"])
def test_every_listed_reason_is_accepted(staff, dish, reason):
    assert staff.post(WASTE, json=good(dish, reason=reason)).status_code == 201


def test_everything_left_over_can_be_thrown_away(staff, dish):
    response = staff.post(WASTE, json=good(dish, leftover_weight_g=500, discarded_weight_g=500))
    assert response.status_code == 201


def test_nothing_thrown_away_is_allowed(staff, dish):
    response = staff.post(WASTE, json=good(dish, discarded_weight_g=0))
    assert response.status_code == 201


def test_audit_entry_is_written_without_the_note(staff, backend, dish):
    staff.post(WASTE, json=good(dish, note="private text"))
    assert backend.audit.actions()[-1] == "waste_recorded"
    entry = backend.audit.entries[-1]
    details = json.loads(entry["details_json"])
    assert details == {
        "food_id": dish,
        "leftover_weight_g": "800.00",
        "discarded_weight_g": "300.00",
        "reason": "end_of_service",
    }
    assert "private text" not in entry["details_json"]


def test_records_are_appended_not_merged(staff, phase7, dish):
    staff.post(WASTE, json=good(dish))
    staff.post(WASTE, json=good(dish))
    assert [w["id"] for w in phase7.wastes] == [1, 2]


# ---- the dish must exist --------------------------------------------------------------------
def test_unknown_dish_is_not_found(staff, phase7):
    response = staff.post(WASTE, json=good(999))
    assert response.status_code == 404
    assert response.get_json()["error"]["code"] == "food_not_found"
    assert phase7.wastes == []


def test_deleted_dish_is_not_found(staff, phase7):
    gone = phase7.add_food("Old", "100", deleted=True)
    assert staff.post(WASTE, json=good(gone)).status_code == 404


def test_failed_audit_write_undoes_the_record(staff, phase7, dish, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("audit table unavailable")

    monkeypatch.setattr(audit_repo, "insert_audit_log", broken)
    assert staff.post(WASTE, json=good(dish)).status_code == 500
    assert phase7.wastes == []


# ---- validation ----------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("changes", "bad_field"),
    [
        ({"food_id": None}, "food_id"),
        ({"food_id": 0}, "food_id"),
        ({"food_id": -1}, "food_id"),
        ({"food_id": "1"}, "food_id"),
        ({"food_id": True}, "food_id"),
        ({"food_id": 1.5}, "food_id"),
        ({"food_id": 2**63}, "food_id"),
        ({"leftover_weight_g": None}, "leftover_weight_g"),
        ({"leftover_weight_g": 0}, "leftover_weight_g"),
        ({"leftover_weight_g": -5}, "leftover_weight_g"),
        ({"leftover_weight_g": "800"}, "leftover_weight_g"),
        ({"leftover_weight_g": True}, "leftover_weight_g"),
        ({"leftover_weight_g": 100001}, "leftover_weight_g"),
        ({"discarded_weight_g": None}, "discarded_weight_g"),
        ({"discarded_weight_g": -1}, "discarded_weight_g"),
        ({"discarded_weight_g": "5"}, "discarded_weight_g"),
        ({"discarded_weight_g": 801}, "discarded_weight_g"),
        ({"reason": "because"}, "reason"),
        ({"reason": 5}, "reason"),
        ({"reason": None}, "reason"),
        ({"note": "x" * 256}, "note"),
        ({"note": "line\nbreak"}, "note"),
        ({"note": "‮evil"}, "note"),
        ({"note": 5}, "note"),
        ({"surprise": 1}, "body"),
    ],
)
def test_bad_input_is_rejected_and_nothing_is_stored(staff, phase7, dish, changes, bad_field):
    payload = good(dish)
    payload.update(changes)
    payload = {k: v for k, v in payload.items() if v is not None or k in changes}
    response = staff.post(WASTE, json=payload)
    assert bad_field in field_errors(response)
    assert phase7.wastes == []


def test_nan_and_infinity_are_rejected(staff, phase7, dish):
    for text in ('{"food_id": %d, "leftover_weight_g": NaN, "discarded_weight_g": 0}',
                 '{"food_id": %d, "leftover_weight_g": Infinity, "discarded_weight_g": 0}'):
        response = staff.post(WASTE, data=text % dish, content_type="application/json")
        assert response.status_code == 400
    assert phase7.wastes == []


@pytest.mark.parametrize("body", [[], "text", 5])
def test_body_must_be_a_json_object(staff, body):
    assert staff.post(WASTE, json=body).status_code == 400


def test_injection_text_is_stored_as_plain_data(staff, phase7, dish):
    payload = "x'; DROP TABLE waste_records; --"
    assert staff.post(WASTE, json=good(dish, note=payload)).status_code == 201
    assert phase7.wastes[0]["note"] == payload
