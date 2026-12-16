"""Dish endpoints: listing and status, adding, deleting."""

from __future__ import annotations

from datetime import timedelta

import pytest
from helpers7 import PASSWORD, field_errors, log_in

from app.repositories import audit_repo, device_repo

FOODS = "/api/v1/foods"


@pytest.fixture
def chef(client, backend, phase7):
    log_in(client, backend, "chef")
    return client


@pytest.fixture
def tray(phase7):
    """A free tray: tare 500 g, load cell limit 20 000 g."""
    return phase7.add_device("tray-pi-01", tray_tare_g="500", max_weight_g="20000")


def add_dish(phase7, backend, name, baseline, net, *, code, seconds_ago=10):
    """A dish on its own tray with one reading (net weight ``net`` grams)."""
    device_id = phase7.add_device(code, tray_tare_g="500", max_weight_g="20000")
    food_id = phase7.add_food(name, baseline, device_id=device_id)
    if net is not None:
        phase7.add_reading(
            food_id, net, measured_at=backend.clock.now - timedelta(seconds=seconds_ago)
        )
    return food_id


# ---- access ------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", FOODS),
        ("get", f"{FOODS}/1"),
        ("post", FOODS),
        ("patch", f"{FOODS}/1"),
        ("delete", f"{FOODS}/1"),
        ("post", f"{FOODS}/1/refills"),
        ("get", f"{FOODS}/1/refills"),
    ],
)
def test_anonymous_users_are_refused(client, phase7, method, path):
    response = getattr(client, method)(path, **({"json": {}} if method in {"post", "patch"} else {}))
    assert response.status_code == 401


@pytest.mark.parametrize("role", ["chef", "manager"])
def test_chef_and_manager_can_both_use_dish_endpoints(client, backend, phase7, tray, role):
    log_in(client, backend, role)
    created = client.post(FOODS, json={"name": "Soup", "baseline_weight_g": 3000})
    assert created.status_code == 201
    assert client.get(FOODS).status_code == 200


# ---- listing and status ------------------------------------------------------------
def test_empty_list(chef):
    assert chef.get(FOODS).get_json() == {"foods": []}


@pytest.mark.parametrize(
    ("net", "percent", "status", "alert"),
    [
        ("3200", 80.0, "normal", False),
        ("2040", 51.0, "normal", False),
        ("2000", 50.0, "low", False),
        ("1240", 31.0, "low", False),
        ("1200", 30.0, "refill_required", True),
        ("0", 0.0, "refill_required", True),
        ("5000", 125.0, "normal", False),
    ],
)
def test_percent_and_status_follow_the_thresholds(chef, backend, phase7, net, percent, status, alert):
    add_dish(phase7, backend, "Fried rice", "4000", net, code="tray-pi-01")
    food = chef.get(FOODS).get_json()["foods"][0]
    assert food["remaining_percent"] == percent
    assert food["status"] == status
    assert food["alert"] is alert
    assert food["net_weight_g"] == float(net)


def test_dish_without_any_reading_is_no_data(chef, backend, phase7):
    add_dish(phase7, backend, "Fried rice", "4000", None, code="tray-pi-01")
    food = chef.get(FOODS).get_json()["foods"][0]
    assert food["status"] == "no_data"
    assert food["remaining_percent"] is None
    assert food["alert"] is False


def test_custom_thresholds_are_respected(chef, backend, phase7):
    device_id = phase7.add_device("tray-pi-01")
    food_id = phase7.add_food("Salad", "1000", low="70", refill="40", device_id=device_id)
    phase7.add_reading(food_id, "600", measured_at=backend.clock.now)
    food = chef.get(FOODS).get_json()["foods"][0]
    assert food["status"] == "low"  # 60% is above 40% and at/below 70%
    assert food["thresholds"] == {"low_percent": 70.0, "refill_percent": 40.0}


def test_dishes_are_listed_by_name_and_deleted_ones_are_hidden(chef, backend, phase7):
    add_dish(phase7, backend, "Zucchini", "1000", "500", code="tray-pi-01")
    add_dish(phase7, backend, "Apple pie", "1000", "500", code="tray-pi-02")
    phase7.add_food("Old dish", "1000", deleted=True)
    names = [f["name"] for f in chef.get(FOODS).get_json()["foods"]]
    assert names == ["Apple pie", "Zucchini"]


def test_device_is_online_when_it_reported_recently(chef, backend, phase7):
    add_dish(phase7, backend, "Fried rice", "4000", "2000", code="tray-pi-01", seconds_ago=20)
    device = chef.get(FOODS).get_json()["foods"][0]["device"]
    assert device["code"] == "tray-pi-01"
    assert device["online"] is True
    assert device["reading_age_seconds"] == 20


def test_device_is_offline_when_nothing_arrived_for_a_while(chef, backend, phase7):
    add_dish(phase7, backend, "Fried rice", "4000", "2000", code="tray-pi-01", seconds_ago=600)
    device = chef.get(FOODS).get_json()["foods"][0]["device"]
    assert device["online"] is False
    assert device["reading_age_seconds"] == 600


def test_offline_limit_comes_from_configuration(make_app, backend, phase7):
    client = make_app(DEVICE_OFFLINE_SECONDS=900).test_client()
    log_in(client, backend, "chef")
    add_dish(phase7, backend, "Fried rice", "4000", "2000", code="tray-pi-01", seconds_ago=600)
    assert client.get(FOODS).get_json()["foods"][0]["device"]["online"] is True


def test_dish_without_a_tray_has_no_device(chef, phase7):
    phase7.add_food("Soup", "3000")
    assert chef.get(FOODS).get_json()["foods"][0]["device"] is None


def test_percent_is_measured_against_the_current_baseline(chef, backend, phase7):
    food_id = add_dish(phase7, backend, "Fried rice", "4000", "2000", code="tray-pi-01")
    assert chef.get(FOODS).get_json()["foods"][0]["remaining_percent"] == 50.0
    phase7.foods[food_id]["baseline"] = "2500"  # the chef chose a new 100%
    assert chef.get(FOODS).get_json()["foods"][0]["remaining_percent"] == 80.0


def test_get_one_dish(chef, backend, phase7):
    food_id = add_dish(phase7, backend, "Fried rice", "4000", "2000", code="tray-pi-01")
    response = chef.get(f"{FOODS}/{food_id}")
    assert response.status_code == 200
    assert response.get_json()["food"]["name"] == "Fried rice"


@pytest.mark.parametrize("food_id", ["999", "0", "99999999999999999999999"])
def test_unknown_dish_is_404(chef, food_id):
    assert chef.get(f"{FOODS}/{food_id}").status_code == 404


def test_deleted_dish_is_404(chef, phase7):
    food_id = phase7.add_food("Old", "1000", deleted=True)
    response = chef.get(f"{FOODS}/{food_id}")
    assert response.status_code == 404
    assert response.get_json()["error"]["code"] == "food_not_found"


def test_non_numeric_id_is_404(chef):
    assert chef.get(f"{FOODS}/abc").status_code == 404
    assert chef.get(f"{FOODS}/1 OR 1=1").status_code == 404


# ---- adding a dish -----------------------------------------------------------------
def test_add_dish_with_a_tray(chef, backend, phase7, tray):
    response = chef.post(
        FOODS,
        json={"name": "Fried rice", "baseline_weight_g": 4000, "device_code": "tray-pi-01"},
    )
    assert response.status_code == 201
    food = response.get_json()["food"]
    assert food["name"] == "Fried rice"
    assert food["baseline_weight_g"] == 4000.0
    assert food["status"] == "no_data"
    assert food["thresholds"] == {"low_percent": 50.0, "refill_percent": 30.0}
    assert food["device"]["code"] == "tray-pi-01"

    assert phase7.devices[tray]["food_id"] == food["id"]
    record = phase7.preparations[0]
    assert (record["record_type"], str(record["amount_g"])) == ("initial", "4000.00")
    assert str(record["baseline_weight_g"]) == "4000.00"
    assert record["weight_before_g"] is None
    assert backend.audit.actions()[-1] == "food_created"


def test_add_dish_without_a_tray(chef, phase7):
    response = chef.post(FOODS, json={"name": "Soup", "baseline_weight_g": 3000})
    assert response.status_code == 201
    assert response.get_json()["food"]["device"] is None


def test_add_dish_with_custom_thresholds(chef):
    response = chef.post(
        FOODS,
        json={
            "name": "Soup",
            "baseline_weight_g": 3000,
            "low_threshold_percent": 60,
            "refill_threshold_percent": 20.5,
        },
    )
    assert response.get_json()["food"]["thresholds"] == {"low_percent": 60.0, "refill_percent": 20.5}


def test_name_is_trimmed_and_normalized(chef):
    response = chef.post(FOODS, json={"name": "  Café  ", "baseline_weight_g": 1000})
    assert response.get_json()["food"]["name"] == "Café"


@pytest.mark.parametrize("name", ["チャーハン", "ထမင်းကြော်", "Crème brûlée", "Curry (hot) #2"])
def test_names_in_any_language_are_accepted(chef, name):
    response = chef.post(FOODS, json={"name": name, "baseline_weight_g": 1000})
    assert response.status_code == 201
    assert response.get_json()["food"]["name"] == name


def test_sql_looking_name_is_stored_as_plain_text(chef, phase7):
    name = "x'; DROP TABLE foods; --"
    response = chef.post(FOODS, json={"name": name, "baseline_weight_g": 1000})
    assert response.status_code == 201
    assert response.get_json()["food"]["name"] == name


def test_duplicate_name_is_409_ignoring_case(chef):
    assert chef.post(FOODS, json={"name": "Soup", "baseline_weight_g": 1000}).status_code == 201
    response = chef.post(FOODS, json={"name": "SOUP", "baseline_weight_g": 1000})
    assert response.status_code == 409
    assert response.get_json()["error"]["code"] == "food_name_taken"


def test_name_can_be_reused_after_the_dish_is_deleted(chef):
    first = chef.post(FOODS, json={"name": "Soup", "baseline_weight_g": 1000}).get_json()["food"]
    assert chef.delete(f"{FOODS}/{first['id']}").status_code == 200
    assert chef.post(FOODS, json={"name": "Soup", "baseline_weight_g": 1000}).status_code == 201


def test_tray_that_already_has_a_dish_is_409(chef, phase7, tray):
    phase7.add_food("Old", "1000", device_id=tray)
    response = chef.post(
        FOODS, json={"name": "New", "baseline_weight_g": 1000, "device_code": "tray-pi-01"}
    )
    assert response.status_code == 409
    assert response.get_json()["error"]["code"] == "device_in_use"
    assert [f["name"] for f in phase7.foods.values()] == ["Old"]


def test_unknown_or_inactive_tray_is_422(chef, phase7):
    phase7.add_device("tray-off", is_active=False)
    for code in ("tray-nope", "tray-off"):
        response = chef.post(
            FOODS, json={"name": "New", "baseline_weight_g": 1000, "device_code": code}
        )
        assert response.status_code == 422
        assert response.get_json()["error"]["code"] == "device_not_found"


def test_baseline_must_fit_the_load_cell_limit(chef, phase7, tray):
    # tray 500 g + 19 600 g food = 20 100 g, above the 20 000 g limit
    too_heavy = chef.post(
        FOODS, json={"name": "A", "baseline_weight_g": 19600, "device_code": "tray-pi-01"}
    )
    assert too_heavy.status_code == 422
    assert too_heavy.get_json()["error"]["code"] == "baseline_exceeds_device_limit"
    assert phase7.foods == {}
    exactly = chef.post(
        FOODS, json={"name": "A", "baseline_weight_g": 19500, "device_code": "tray-pi-01"}
    )
    assert exactly.status_code == 201


def test_losing_the_tray_race_undoes_everything(chef, phase7, tray, monkeypatch):
    monkeypatch.setattr(device_repo, "assign_food", lambda *args: False)
    response = chef.post(
        FOODS, json={"name": "New", "baseline_weight_g": 1000, "device_code": "tray-pi-01"}
    )
    assert response.status_code == 409
    assert phase7.foods == {}
    assert phase7.preparations == []


@pytest.mark.parametrize(
    ("payload", "bad_field"),
    [
        ({}, "name"),
        ({"name": "A"}, "baseline_weight_g"),
        ({"name": "", "baseline_weight_g": 100}, "name"),
        ({"name": "   ", "baseline_weight_g": 100}, "name"),
        ({"name": "x" * 101, "baseline_weight_g": 100}, "name"),
        ({"name": 5, "baseline_weight_g": 100}, "name"),
        ({"name": None, "baseline_weight_g": 100}, "name"),
        ({"name": "A‮B", "baseline_weight_g": 100}, "name"),
        ({"name": "A\nB", "baseline_weight_g": 100}, "name"),
        ({"name": "A\u0000B", "baseline_weight_g": 100}, "name"),
        ({"name": "A", "baseline_weight_g": 0}, "baseline_weight_g"),
        ({"name": "A", "baseline_weight_g": 0.001}, "baseline_weight_g"),
        ({"name": "A", "baseline_weight_g": -5}, "baseline_weight_g"),
        ({"name": "A", "baseline_weight_g": "4000"}, "baseline_weight_g"),
        ({"name": "A", "baseline_weight_g": True}, "baseline_weight_g"),
        ({"name": "A", "baseline_weight_g": 100001}, "baseline_weight_g"),
        ({"name": "A", "baseline_weight_g": 1e308}, "baseline_weight_g"),
        ({"name": "A", "baseline_weight_g": [1]}, "baseline_weight_g"),
        ({"name": "A", "baseline_weight_g": 100, "device_code": "x"}, "device_code"),
        ({"name": "A", "baseline_weight_g": 100, "device_code": 7}, "device_code"),
        ({"name": "A", "baseline_weight_g": 100, "device_code": "bad code!"}, "device_code"),
        ({"name": "A", "baseline_weight_g": 100, "low_threshold_percent": 0}, "low_threshold_percent"),
        ({"name": "A", "baseline_weight_g": 100, "low_threshold_percent": 101}, "low_threshold_percent"),
        ({"name": "A", "baseline_weight_g": 100, "refill_threshold_percent": 50}, "refill_threshold_percent"),
        (
            {"name": "A", "baseline_weight_g": 100, "low_threshold_percent": 40,
             "refill_threshold_percent": 60},
            "refill_threshold_percent",
        ),
        ({"name": "A", "baseline_weight_g": 100, "is_admin": True}, "body"),
    ],
)
def test_invalid_new_dish_is_a_400_naming_the_field(chef, phase7, payload, bad_field):
    assert bad_field in field_errors(chef.post(FOODS, json=payload))
    assert phase7.foods == {}


@pytest.mark.parametrize("raw", ["NaN", "Infinity", "-Infinity"])
def test_non_finite_numbers_are_rejected(chef, raw):
    response = chef.post(
        FOODS,
        data='{"name": "A", "baseline_weight_g": %s}' % raw,
        content_type="application/json",
    )
    assert "baseline_weight_g" in field_errors(response)


@pytest.mark.parametrize("body", ["[]", "5", '"text"', "null"])
def test_body_must_be_a_json_object(chef, body):
    response = chef.post(FOODS, data=body, content_type="application/json")
    assert response.status_code == 400


# ---- deleting a dish ---------------------------------------------------------------
def test_delete_hides_the_dish_frees_the_tray_and_keeps_history(chef, backend, phase7, tray):
    created = chef.post(
        FOODS, json={"name": "Fried rice", "baseline_weight_g": 4000, "device_code": "tray-pi-01"}
    ).get_json()["food"]
    response = chef.delete(f"{FOODS}/{created['id']}")
    assert response.status_code == 200
    assert response.get_json() == {"status": "deleted", "id": created["id"]}

    assert chef.get(FOODS).get_json() == {"foods": []}
    assert phase7.devices[tray]["food_id"] is None
    assert phase7.foods[created["id"]]["deleted"] is True  # soft delete: the row remains
    assert len(phase7.preparations) == 1  # history kept
    assert backend.audit.actions()[-1] == "food_deleted"


def test_a_new_dish_can_use_the_freed_tray(chef, tray):
    first = chef.post(
        FOODS, json={"name": "A", "baseline_weight_g": 1000, "device_code": "tray-pi-01"}
    ).get_json()["food"]
    chef.delete(f"{FOODS}/{first['id']}")
    second = chef.post(
        FOODS, json={"name": "B", "baseline_weight_g": 1000, "device_code": "tray-pi-01"}
    )
    assert second.status_code == 201


def test_deleting_twice_or_an_unknown_dish_is_404(chef, phase7):
    food_id = phase7.add_food("Soup", "1000")
    assert chef.delete(f"{FOODS}/{food_id}").status_code == 200
    assert chef.delete(f"{FOODS}/{food_id}").status_code == 404
    assert chef.delete(f"{FOODS}/999").status_code == 404


def test_failed_audit_write_undoes_the_delete(chef, phase7, monkeypatch):
    food_id = phase7.add_food("Soup", "1000")

    def broken(*args, **kwargs):
        raise RuntimeError("audit table unavailable")

    monkeypatch.setattr(audit_repo, "insert_audit_log", broken)
    assert chef.delete(f"{FOODS}/{food_id}").status_code == 500
    assert phase7.foods[food_id]["deleted"] is False


# ---- CSRF --------------------------------------------------------------------------
def test_state_changing_requests_need_the_csrf_token(make_app, backend, phase7):
    client = make_app(WTF_CSRF_ENABLED=True).test_client()
    backend.make_user("chef01", PASSWORD, "chef")
    token = client.get("/api/v1/auth/csrf").get_json()["csrf_token"]
    login = client.post(
        "/api/v1/auth/login",
        json={"login_id": "chef01", "password": PASSWORD},
        headers={"X-CSRFToken": token},
    )
    token = login.get_json()["csrf_token"]

    payload = {"name": "Soup", "baseline_weight_g": 1000}
    refused = client.post(FOODS, json=payload)
    assert refused.status_code == 400
    assert refused.get_json()["error"]["code"] == "csrf_failed"
    assert phase7.foods == {}

    created = client.post(FOODS, json=payload, headers={"X-CSRFToken": token})
    assert created.status_code == 201
    food_id = created.get_json()["food"]["id"]
    assert client.delete(f"{FOODS}/{food_id}").status_code == 400
    assert client.delete(f"{FOODS}/{food_id}", headers={"X-CSRFToken": token}).status_code == 200


def test_database_outage_is_a_clean_503(chef, monkeypatch):
    from app.exceptions import DatabaseUnavailableError

    def down(*args, **kwargs):
        raise DatabaseUnavailableError("mysql unreachable")

    monkeypatch.setattr("app.repositories.food_repo.list_active_views", down)
    response = chef.get(FOODS)
    assert response.status_code == 503
    assert "mysql" not in response.get_data(as_text=True)


# ---- editing a dish ----------------------------------------------------------------
def test_edit_renames_a_dish_and_keeps_the_100_percent(chef, backend, phase7):
    created = chef.post(FOODS, json={"name": "Curry", "baseline_weight_g": 2000}).get_json()["food"]
    response = chef.patch(f"{FOODS}/{created['id']}", json={"name": "Chicken curry"})
    assert response.status_code == 200
    food = response.get_json()["food"]
    assert food["name"] == "Chicken curry"
    assert food["baseline_weight_g"] == 2000.0
    assert len(phase7.preparations) == 1  # no new history row: the 100% did not change
    assert backend.audit.actions()[-1] == "food_updated"


def test_edit_changes_the_alert_levels(chef):
    created = chef.post(FOODS, json={"name": "Soup", "baseline_weight_g": 3000}).get_json()["food"]
    response = chef.patch(
        f"{FOODS}/{created['id']}", json={"low_threshold_percent": 60, "refill_threshold_percent": 20}
    )
    assert response.status_code == 200
    assert response.get_json()["food"]["thresholds"] == {"low_percent": 60.0, "refill_percent": 20.0}


def test_edit_one_level_is_checked_against_the_stored_other_level(chef):
    created = chef.post(FOODS, json={"name": "Soup", "baseline_weight_g": 3000}).get_json()["food"]
    # stored levels are 50 / 30: a refill level of 55 would be above the low level
    response = chef.patch(f"{FOODS}/{created['id']}", json={"refill_threshold_percent": 55})
    assert response.status_code == 422
    assert response.get_json()["error"]["code"] == "invalid_thresholds"


def test_edit_to_a_name_used_by_another_dish_is_409_but_own_name_is_fine(chef):
    chef.post(FOODS, json={"name": "Rice", "baseline_weight_g": 1000})
    other = chef.post(FOODS, json={"name": "Soup", "baseline_weight_g": 1000}).get_json()["food"]
    clash = chef.patch(f"{FOODS}/{other['id']}", json={"name": "rice"})
    assert clash.status_code == 409
    assert clash.get_json()["error"]["code"] == "food_name_taken"
    same = chef.patch(f"{FOODS}/{other['id']}", json={"name": "Soup"})
    assert same.status_code == 200


def test_the_100_percent_cannot_be_edited(chef):
    created = chef.post(FOODS, json={"name": "Soup", "baseline_weight_g": 3000}).get_json()["food"]
    response = chef.patch(f"{FOODS}/{created['id']}", json={"baseline_weight_g": 5000})
    assert response.status_code == 400
    assert "baseline_weight_g" in field_errors(response)
    assert chef.get(f"{FOODS}/{created['id']}").get_json()["food"]["baseline_weight_g"] == 3000.0


@pytest.mark.parametrize(
    ("payload", "bad_field"),
    [
        ({}, "body"),
        ({"name": ""}, "name"),
        ({"name": "x" * 101}, "name"),
        ({"unknown": 1}, "body"),
        ({"low_threshold_percent": 150}, "low_threshold_percent"),
        ({"low_threshold_percent": 30, "refill_threshold_percent": 40}, "refill_threshold_percent"),
    ],
)
def test_invalid_edit_is_a_400_naming_the_field(chef, payload, bad_field):
    created = chef.post(FOODS, json={"name": "Soup", "baseline_weight_g": 3000}).get_json()["food"]
    response = chef.patch(f"{FOODS}/{created['id']}", json=payload)
    assert response.status_code == 400
    assert bad_field in field_errors(response)


def test_edit_unknown_or_deleted_dish_is_404(chef):
    assert chef.patch(f"{FOODS}/999", json={"name": "A"}).status_code == 404
    created = chef.post(FOODS, json={"name": "Soup", "baseline_weight_g": 3000}).get_json()["food"]
    chef.delete(f"{FOODS}/{created['id']}")
    assert chef.patch(f"{FOODS}/{created['id']}", json={"name": "A"}).status_code == 404


def test_failed_audit_write_undoes_the_edit(chef, phase7, monkeypatch):
    created = chef.post(FOODS, json={"name": "Soup", "baseline_weight_g": 3000}).get_json()["food"]

    def broken(*args, **kwargs):
        raise RuntimeError("audit down")

    monkeypatch.setattr(audit_repo, "insert_entry", broken, raising=False)
    from app.services import audit_service

    monkeypatch.setattr(audit_service, "record", broken)
    chef.patch(f"{FOODS}/{created['id']}", json={"name": "Changed"})
    assert phase7.foods[created["id"]]["name"] == "Soup"
