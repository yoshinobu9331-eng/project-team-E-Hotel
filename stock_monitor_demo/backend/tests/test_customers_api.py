"""Headcount: walk-ins, checkouts and reservations."""

from __future__ import annotations

import pytest
from helpers7 import field_errors, log_in

from app.repositories import customer_repo
from app.services import customer_service

CUSTOMERS = "/api/v1/customers"
RESERVATIONS = "/api/v1/reservations"


@pytest.fixture
def staff(client, backend, phase7):
    log_in(client, backend, "chef")
    return client


def counts(response):
    body = response.get_json()["counts"]
    return body["current_count"], body["expected_count"]


def live(staff):
    return counts(staff.get(CUSTOMERS))


def reserve(staff, party_size, **extra):
    response = staff.post(RESERVATIONS, json={"party_size": party_size, **extra})
    assert response.status_code == 201, response.get_data(as_text=True)
    return response.get_json()["reservation"]["id"]


# ---- access ------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", CUSTOMERS),
        ("post", f"{CUSTOMERS}/walk-ins"),
        ("post", f"{CUSTOMERS}/checkouts"),
        ("post", RESERVATIONS),
        ("post", f"{RESERVATIONS}/1/cancel"),
        ("post", f"{RESERVATIONS}/1/check-in"),
    ],
)
def test_anonymous_users_are_refused(client, phase7, method, path):
    response = getattr(client, method)(path, **({"json": {}} if method == "post" else {}))
    assert response.status_code == 401


@pytest.mark.parametrize("role", ["chef", "manager"])
def test_chef_and_manager_can_both_record_headcount(client, backend, phase7, role):
    log_in(client, backend, role)
    assert client.post(f"{CUSTOMERS}/walk-ins", json={"party_size": 2}).status_code == 201
    assert client.get(CUSTOMERS).status_code == 200


# ---- the counting rules ------------------------------------------------------------
def test_starts_at_zero(staff):
    body = staff.get(CUSTOMERS).get_json()
    assert (body["counts"]["current_count"], body["counts"]["expected_count"]) == (0, 0)
    assert body["reservations"] == []


def test_walk_in_increases_current(staff):
    response = staff.post(f"{CUSTOMERS}/walk-ins", json={"party_size": 3})
    assert response.status_code == 201
    assert counts(response) == (3, 0)


def test_checkout_decreases_current(staff):
    staff.post(f"{CUSTOMERS}/walk-ins", json={"party_size": 5})
    response = staff.post(f"{CUSTOMERS}/checkouts", json={"party_size": 2})
    assert response.status_code == 201
    assert counts(response) == (3, 0)


def test_checkout_of_more_people_than_inside_is_refused_and_changes_nothing(staff, phase7):
    staff.post(f"{CUSTOMERS}/walk-ins", json={"party_size": 2})
    response = staff.post(f"{CUSTOMERS}/checkouts", json={"party_size": 3})
    assert response.status_code == 409
    assert response.get_json()["error"]["code"] == "count_below_zero"
    assert live(staff) == (2, 0)
    assert len(phase7.events) == 1


def test_confirming_a_reservation_increases_expected(staff):
    response = staff.post(RESERVATIONS, json={"party_size": 4, "reference_label": "Table 5"})
    assert response.status_code == 201
    body = response.get_json()
    assert counts(response) == (0, 4)
    assert body["reservation"]["status"] == "confirmed"
    assert body["reservation"]["reference_label"] == "Table 5"


def test_cancelling_a_reservation_removes_it_from_expected(staff):
    reservation_id = reserve(staff, 4)
    response = staff.post(f"{RESERVATIONS}/{reservation_id}/cancel")
    assert response.status_code == 200
    assert response.get_json()["status"] == "cancelled"
    assert counts(response) == (0, 0)
    assert staff.get(CUSTOMERS).get_json()["reservations"] == []


def test_check_in_moves_the_group_from_expected_to_current(staff):
    reservation_id = reserve(staff, 4)
    staff.post(f"{CUSTOMERS}/walk-ins", json={"party_size": 2})
    response = staff.post(f"{RESERVATIONS}/{reservation_id}/check-in")
    assert response.status_code == 200
    assert response.get_json()["status"] == "checked_in"
    assert counts(response) == (6, 0)


def test_a_whole_evening(staff):
    staff.post(f"{CUSTOMERS}/walk-ins", json={"party_size": 3})      # current 3
    first = reserve(staff, 4)                                         # expected 4
    second = reserve(staff, 2)                                        # expected 6
    assert live(staff) == (3, 6)
    staff.post(f"{RESERVATIONS}/{second}/cancel")                     # expected 4
    assert live(staff) == (3, 4)
    staff.post(f"{RESERVATIONS}/{first}/check-in")                    # current 7, expected 0
    assert live(staff) == (7, 0)
    staff.post(f"{CUSTOMERS}/checkouts", json={"party_size": 5})      # current 2
    assert live(staff) == (2, 0)


def test_every_change_is_written_to_the_ledger(staff, phase7, backend):
    user_id = backend.store.rows and next(iter(backend.store.rows))
    staff.post(f"{CUSTOMERS}/walk-ins", json={"party_size": 3})
    reservation_id = reserve(staff, 4)
    staff.post(f"{RESERVATIONS}/{reservation_id}/check-in")
    staff.post(f"{CUSTOMERS}/checkouts", json={"party_size": 1})
    ledger = [
        (e["event_type"], e["party_size"], e["reservation_id"], e["current_after"], e["expected_after"])
        for e in phase7.events
    ]
    assert ledger == [
        ("walk_in_arrival", 3, None, 3, 0),
        ("reservation_confirmed", 4, reservation_id, 3, 4),
        ("reservation_check_in", 4, reservation_id, 7, 0),
        ("checkout", 1, None, 6, 0),
    ]
    assert {e["created_by"] for e in phase7.events} == {user_id}


def test_the_ledger_uses_the_server_clock(staff, phase7, backend):
    staff.post(f"{CUSTOMERS}/walk-ins", json={"party_size": 1})
    assert phase7.events[0]["created_at"] == backend.clock.now


# ---- a reservation can only be used once ------------------------------------------------
@pytest.mark.parametrize("first", ["cancel", "check-in"])
@pytest.mark.parametrize("second", ["cancel", "check-in"])
def test_a_finished_reservation_cannot_be_changed_again(staff, phase7, first, second):
    reservation_id = reserve(staff, 4)
    assert staff.post(f"{RESERVATIONS}/{reservation_id}/{first}").status_code == 200
    before = live(staff)
    response = staff.post(f"{RESERVATIONS}/{reservation_id}/{second}")
    assert response.status_code == 409
    assert response.get_json()["error"]["code"] == "reservation_not_confirmed"
    assert live(staff) == before


@pytest.mark.parametrize("action", ["cancel", "check-in"])
def test_unknown_reservation_is_404(staff, action):
    assert staff.post(f"{RESERVATIONS}/999/{action}").status_code == 404
    assert staff.post(f"{RESERVATIONS}/0/{action}").status_code == 404
    assert staff.post(f"{RESERVATIONS}/abc/{action}").status_code == 404


def test_waiting_reservations_are_listed_soonest_first(staff):
    reserve(staff, 2, reservation_time="2026-11-29T20:00:00+09:00")  # 11:00 UTC
    reserve(staff, 3)                                                # no time: last
    reserve(staff, 4, reservation_time="2026-11-29T19:00:00+09:00")  # 10:00 UTC
    sizes = [r["party_size"] for r in staff.get(CUSTOMERS).get_json()["reservations"]]
    assert sizes == [4, 2, 3]


def test_reservation_time_is_stored_in_utc(staff):
    response = staff.post(
        RESERVATIONS, json={"party_size": 2, "reservation_time": "2026-11-29T20:00:00+09:00"}
    )
    assert response.get_json()["reservation"]["reservation_time"] == "2026-11-29T11:00:00.000Z"


# ---- all-or-nothing -------------------------------------------------------------------
def test_failed_ledger_write_undoes_the_count_change(staff, phase7, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("ledger unavailable")

    monkeypatch.setattr(customer_repo, "insert_event", broken)
    assert staff.post(f"{CUSTOMERS}/walk-ins", json={"party_size": 3}).status_code == 500
    assert phase7.counts == {"current": 0, "expected": 0}


def test_failed_ledger_write_undoes_a_new_reservation(staff, phase7, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("ledger unavailable")

    monkeypatch.setattr(customer_repo, "insert_event", broken)
    assert staff.post(RESERVATIONS, json={"party_size": 4}).status_code == 500
    assert phase7.reservations == {}
    assert phase7.counts == {"current": 0, "expected": 0}


def test_failed_ledger_write_leaves_a_reservation_untouched(staff, phase7, monkeypatch):
    reservation_id = reserve(staff, 4)

    def broken(*args, **kwargs):
        raise RuntimeError("ledger unavailable")

    monkeypatch.setattr(customer_repo, "insert_event", broken)
    assert staff.post(f"{RESERVATIONS}/{reservation_id}/check-in").status_code == 500
    assert phase7.reservations[reservation_id]["status"] == "confirmed"
    assert phase7.counts == {"current": 0, "expected": 4}


def test_counts_are_capped(staff, phase7):
    phase7.counts = {"current": customer_service.MAX_COUNT - 1, "expected": 0}
    response = staff.post(f"{CUSTOMERS}/walk-ins", json={"party_size": 2})
    assert response.status_code == 409
    assert response.get_json()["error"]["code"] == "count_too_large"


def test_the_counts_row_is_locked_before_any_change(staff, phase7, monkeypatch):
    calls = []
    original = phase7.get_counts_for_update
    monkeypatch.setattr(
        customer_repo, "get_counts_for_update", lambda c: (calls.append("lock"), original(c))[1]
    )
    reservation_id = reserve(staff, 2)
    staff.post(f"{CUSTOMERS}/walk-ins", json={"party_size": 1})
    staff.post(f"{CUSTOMERS}/checkouts", json={"party_size": 1})
    staff.post(f"{RESERVATIONS}/{reservation_id}/check-in")
    assert len(calls) == 4  # one lock per change, taken first


# ---- validation -----------------------------------------------------------------------
@pytest.mark.parametrize("party_size", [0, -1, 501, 1.5, "3", True, None, [3], {"n": 3}, 10**30])
def test_invalid_party_size_is_refused(staff, phase7, party_size):
    for path in (f"{CUSTOMERS}/walk-ins", f"{CUSTOMERS}/checkouts", RESERVATIONS):
        assert "party_size" in field_errors(staff.post(path, json={"party_size": party_size}))
    assert phase7.events == []


def test_party_size_boundaries_are_accepted(staff):
    assert staff.post(f"{CUSTOMERS}/walk-ins", json={"party_size": 1}).status_code == 201
    assert staff.post(f"{CUSTOMERS}/walk-ins", json={"party_size": 500}).status_code == 201


@pytest.mark.parametrize(
    ("payload", "bad_field"),
    [
        ({}, "party_size"),
        ({"party_size": 2, "extra": 1}, "body"),
        ({"party_size": 2, "reference_label": "x" * 51}, "reference_label"),
        ({"party_size": 2, "reference_label": "a\nb"}, "reference_label"),
        ({"party_size": 2, "reference_label": 7}, "reference_label"),
        ({"party_size": 2, "reservation_time": "2026-11-29T20:00:00"}, "reservation_time"),
        ({"party_size": 2, "reservation_time": "tomorrow"}, "reservation_time"),
        ({"party_size": 2, "reservation_time": 12345}, "reservation_time"),
        ({"party_size": 2, "reservation_time": "2020-01-01T00:00:00Z"}, "reservation_time"),
        ({"party_size": 2, "reservation_time": "2030-01-01T00:00:00Z"}, "reservation_time"),
    ],
)
def test_invalid_reservation_is_refused(staff, phase7, payload, bad_field):
    assert bad_field in field_errors(staff.post(RESERVATIONS, json=payload))
    assert phase7.reservations == {}


def test_unknown_fields_are_refused_on_walk_ins(staff):
    assert "body" in field_errors(staff.post(f"{CUSTOMERS}/walk-ins", json={"party_size": 2, "current_count": 99}))


def test_a_blank_label_is_stored_as_nothing(staff):
    response = staff.post(RESERVATIONS, json={"party_size": 2, "reference_label": "   "})
    assert response.get_json()["reservation"]["reference_label"] is None


def test_headcount_changes_need_the_csrf_token(make_app, backend, phase7):
    from helpers7 import PASSWORD

    client = make_app(WTF_CSRF_ENABLED=True).test_client()
    backend.make_user("chef01", PASSWORD, "chef")
    token = client.get("/api/v1/auth/csrf").get_json()["csrf_token"]
    token = client.post(
        "/api/v1/auth/login",
        json={"login_id": "chef01", "password": PASSWORD},
        headers={"X-CSRFToken": token},
    ).get_json()["csrf_token"]
    assert client.post(f"{CUSTOMERS}/walk-ins", json={"party_size": 2}).status_code == 400
    assert phase7.counts == {"current": 0, "expected": 0}
    ok = client.post(f"{CUSTOMERS}/walk-ins", json={"party_size": 2}, headers={"X-CSRFToken": token})
    assert ok.status_code == 201
