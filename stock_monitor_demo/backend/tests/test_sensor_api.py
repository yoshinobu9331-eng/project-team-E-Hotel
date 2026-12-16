"""POST /api/v1/sensor/weight: authentication, validation, replay and storage."""

from __future__ import annotations

import pytest

from app.exceptions import DatabaseUnavailableError

TOKEN = "t" * 43
URL = "/api/v1/sensor/weight"


def headers(device="tray-pi-01", token=TOKEN):
    return {"X-Device-ID": device, "Authorization": f"Bearer {token}"}


def body(sequence=1, weight=5200.5, clock=None, **extra):
    data = {
        "sequence": sequence,
        "measured_at": (clock.now.isoformat() + "Z") if clock else "2026-11-29T12:00:00Z",
        "gross_weight_g": weight,
    }
    data.update(extra)
    return data


@pytest.fixture
def pi(sensor, backend):
    """A registered device with a dish assigned (tare 500 g, 100% = 4000 g)."""
    food_id = sensor.add_food("Fried rice", "4000")
    sensor.add_device(food_id=food_id, tray_tare_g="500", max_weight_g="20000")
    return sensor


def send(client, backend, payload=None, hdrs=None, **kwargs):
    # `is None`, not `or`: an empty {} must be sent as an empty body.
    if payload is None:
        payload = body(clock=backend.clock)
    return client.post(URL, json=payload, headers=hdrs or headers(), **kwargs)


# ---- success ---------------------------------------------------------------------
def test_valid_measurement_is_stored_with_net_weight_and_percent(client, backend, pi):
    response = send(client, backend, body(1, 2500, backend.clock))
    assert response.status_code == 201
    assert response.get_json() == {"status": "accepted", "record_id": 1}
    record = pi.weights[0]
    assert str(record["gross_weight_g"]) == "2500.00"
    assert str(record["net_weight_g"]) == "2000.00"  # 2500 - 500 tray
    assert str(record["remaining_percent"]) == "50.00"  # 2000 / 4000
    assert record["food_id"] == 1
    assert record["is_heartbeat"] is False


def test_heartbeat_flag_is_stored(client, backend, pi):
    send(client, backend, body(1, 3000, backend.clock, heartbeat=True))
    assert pi.weights[0]["is_heartbeat"] is True


def test_sequence_and_last_seen_are_updated(client, backend, pi):
    send(client, backend, body(7, 3000, backend.clock))
    assert pi.devices[1]["last_sequence"] == 7
    assert pi.devices[1]["last_seen_at"] == backend.clock.now


def test_percent_can_exceed_100_when_overfilled(client, backend, pi):
    send(client, backend, body(1, 5500, backend.clock))
    assert str(pi.weights[0]["remaining_percent"]) == "125.00"


def test_net_weight_never_goes_negative(client, backend, pi):
    send(client, backend, body(1, 100, backend.clock))
    assert str(pi.weights[0]["net_weight_g"]) == "0.00"
    assert str(pi.weights[0]["remaining_percent"]) == "0.00"


def test_device_without_a_dish_still_stores_the_raw_reading(client, backend, sensor):
    sensor.add_device(food_id=None)
    assert send(client, backend, body(1, 3000, backend.clock)).status_code == 201
    record = sensor.weights[0]
    assert record["food_id"] is None
    assert record["net_weight_g"] is None and record["remaining_percent"] is None


def test_deleted_dish_is_treated_as_unassigned(client, backend, sensor):
    food_id = sensor.add_food("Old dish", "4000", deleted=True)
    sensor.add_device(food_id=food_id)
    assert send(client, backend, body(1, 3000, backend.clock)).status_code == 201
    assert sensor.weights[0]["food_id"] is None


def test_timezone_offsets_are_converted_to_utc(client, backend, pi):
    payload = body(1, 3000, backend.clock)
    payload["measured_at"] = "2026-11-29T21:00:00+09:00"
    assert send(client, backend, payload).status_code == 201
    assert pi.weights[0]["measured_at"].hour == 12


def test_accepts_integer_weights(client, backend, pi):
    assert send(client, backend, body(1, 3000, backend.clock)).status_code == 201


def test_no_csrf_token_is_needed_for_devices(make_app, backend, sensor):
    client = make_app(WTF_CSRF_ENABLED=True).test_client()
    food_id = sensor.add_food()
    sensor.add_device(food_id=food_id)
    assert send(client, backend, body(1, 3000, backend.clock)).status_code == 201


# ---- authentication --------------------------------------------------------------
GENERIC = "Invalid device credentials."


def assert_rejected(response):
    assert response.status_code == 401
    assert response.get_json()["error"]["code"] == "invalid_device_credentials"
    assert response.get_json()["error"]["message"] == GENERIC
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_missing_credentials_are_rejected(client, backend, pi):
    assert_rejected(client.post(URL, json=body(clock=backend.clock)))


def test_wrong_token_is_rejected(client, backend, pi):
    assert_rejected(send(client, backend, hdrs=headers(token="x" * 43)))


def test_unknown_device_looks_the_same_as_a_wrong_token(client, backend, pi):
    unknown = send(client, backend, hdrs=headers(device="no-such-pi"))
    wrong = send(client, backend, hdrs=headers(token="x" * 43))
    assert_rejected(unknown)
    assert unknown.get_json()["error"]["message"] == wrong.get_json()["error"]["message"]


def test_inactive_device_is_rejected(client, backend, sensor):
    sensor.add_device(is_active=False)
    assert_rejected(send(client, backend))


@pytest.mark.parametrize(
    "bad_headers",
    [
        {"X-Device-ID": "tray-pi-01", "Authorization": TOKEN},
        {"X-Device-ID": "tray-pi-01", "Authorization": f"Basic {TOKEN}"},
        {"X-Device-ID": "tray-pi-01", "Authorization": "Bearer short"},
        {"X-Device-ID": "tray pi 01", "Authorization": f"Bearer {TOKEN}"},
        {"X-Device-ID": "x'; DROP TABLE devices; --", "Authorization": f"Bearer {TOKEN}"},
        {"X-Device-ID": "", "Authorization": f"Bearer {TOKEN}"},
    ],
)
def test_malformed_credentials_are_rejected_without_a_lookup(client, backend, pi, bad_headers):
    assert_rejected(client.post(URL, json=body(clock=backend.clock), headers=bad_headers))
    assert pi.weights == []


def test_a_staff_session_cannot_stand_in_for_device_credentials(client, backend, pi):
    backend.make_user("manager01", "correct-horse-battery-9", "manager")
    client.post(
        "/api/v1/auth/login", json={"login_id": "manager01", "password": "correct-horse-battery-9"}
    )
    assert_rejected(client.post(URL, json=body(clock=backend.clock)))


def test_a_device_token_does_not_open_staff_endpoints(client, backend, pi):
    assert client.get("/api/v1/auth/me", headers=headers()).status_code == 401


def test_auth_is_checked_before_the_body_is_read(client, backend, pi):
    response = client.post(URL, data="{not json", content_type="application/json")
    assert response.status_code == 401


def test_failed_authentication_is_logged_without_the_token(client, backend, pi, caplog):
    with caplog.at_level("WARNING"):
        send(client, backend, hdrs=headers(token="secret-wrong-token-value-123456"))
    assert "Device authentication failed" in caplog.text
    assert "secret-wrong-token-value-123456" not in caplog.text


def test_repeated_bad_credentials_are_rate_limited(make_app, backend, sensor):
    client = make_app(SENSOR_AUTH_FAILURE_LIMIT="3 per minute").test_client()
    sensor.add_device()
    for _ in range(3):
        assert send(client, backend, hdrs=headers(token="x" * 43)).status_code == 401
    response = send(client, backend, hdrs=headers(token="x" * 43))
    assert response.status_code == 429
    assert response.get_json()["error"]["code"] == "rate_limited"


def test_good_requests_do_not_use_up_the_failure_limit(make_app, backend, sensor):
    client = make_app(SENSOR_AUTH_FAILURE_LIMIT="2 per minute").test_client()
    sensor.add_device(food_id=sensor.add_food())
    for sequence in range(1, 6):
        assert send(client, backend, body(sequence, 3000, backend.clock)).status_code == 201


def test_overall_request_rate_is_limited(make_app, backend, sensor):
    client = make_app(SENSOR_RATE_LIMIT="2 per minute").test_client()
    sensor.add_device(food_id=sensor.add_food())
    assert send(client, backend, body(1, 3000, backend.clock)).status_code == 201
    assert send(client, backend, body(2, 3000, backend.clock)).status_code == 201
    assert send(client, backend, body(3, 3000, backend.clock)).status_code == 429


# ---- validation ------------------------------------------------------------------
def test_missing_fields_are_reported(client, backend, pi):
    response = send(client, backend, {})
    assert response.status_code == 400
    assert set(response.get_json()["error"]["details"]["fields"]) == {
        "sequence",
        "measured_at",
        "gross_weight_g",
    }


@pytest.mark.parametrize("weight", [-1, -0.01, "5200", None, True, [5200], {"a": 1}])
def test_invalid_weights_are_rejected(client, backend, pi, weight):
    response = send(client, backend, body(1, weight, backend.clock))
    assert response.status_code == 400
    assert "gross_weight_g" in response.get_json()["error"]["details"]["fields"]
    assert pi.weights == []


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
def test_nan_and_infinity_are_rejected(client, backend, pi, token):
    """Python's JSON parser accepts these tokens, so they must be blocked explicitly."""
    raw = (
        '{"sequence": 1, "measured_at": "%sZ", "gross_weight_g": %s}'
        % (backend.clock.now.isoformat(), token)
    )
    response = client.post(URL, data=raw, content_type="application/json", headers=headers())
    assert response.status_code == 400
    assert "gross_weight_g" in response.get_json()["error"]["details"]["fields"]
    assert pi.weights == []


def test_weight_above_the_hard_ceiling_is_a_400(client, backend, pi):
    assert send(client, backend, body(1, 100001, backend.clock)).status_code == 400


@pytest.mark.parametrize("sequence", [0, -5, 1.5, "1", None, True, 2**53])
def test_invalid_sequence_numbers_are_rejected(client, backend, pi, sequence):
    response = send(client, backend, body(sequence, 3000, backend.clock))
    assert response.status_code == 400
    assert "sequence" in response.get_json()["error"]["details"]["fields"]


@pytest.mark.parametrize(
    "when",
    ["yesterday", "2026-11-29 12:00:00", "2026-11-29T12:00:00", "", 12345, None, "9999-12-31T23:59:59Z"],
)
def test_invalid_timestamps_are_rejected(client, backend, pi, when):
    payload = body(1, 3000, backend.clock)
    payload["measured_at"] = when
    response = send(client, backend, payload)
    assert response.status_code == 400
    assert "measured_at" in response.get_json()["error"]["details"]["fields"]


def test_timestamp_too_old_is_rejected(client, backend, pi):
    payload = body(1, 3000, backend.clock)
    payload["measured_at"] = "2026-10-01T00:00:00Z"
    assert send(client, backend, payload).status_code == 400


def test_a_few_seconds_of_clock_drift_is_tolerated(client, backend, pi):
    payload = body(1, 3000, backend.clock)
    payload["measured_at"] = "2026-11-29T12:00:30Z"  # 30 s ahead of the fake server clock
    assert send(client, backend, payload).status_code == 201


def test_a_timestamp_far_in_the_future_is_rejected(client, backend, pi):
    payload = body(1, 3000, backend.clock)
    payload["measured_at"] = "2026-11-29T13:00:00Z"
    assert send(client, backend, payload).status_code == 400


def test_a_reading_queued_during_a_long_outage_is_accepted(client, backend, pi):
    payload = body(1, 3000, backend.clock)
    payload["measured_at"] = "2026-11-27T08:00:00Z"
    assert send(client, backend, payload).status_code == 201


def test_unknown_fields_are_rejected(client, backend, pi):
    response = send(client, backend, body(1, 3000, backend.clock, food_id=99))
    assert response.status_code == 400
    assert "food_id" not in response.get_data(as_text=True)


def test_food_id_cannot_be_chosen_by_the_device(client, backend, pi):
    """The dish comes from the server's device record, never from the request."""
    send(client, backend, body(1, 3000, backend.clock))
    assert pi.weights[0]["food_id"] == pi.devices[1]["food_id"]


def test_heartbeat_must_be_a_boolean(client, backend, pi):
    response = send(client, backend, body(1, 3000, backend.clock, heartbeat="yes"))
    assert response.status_code == 400


def test_json_array_body_is_rejected(client, backend, pi):
    assert send(client, backend, [1, 2, 3]).status_code == 400


def test_invalid_json_is_rejected(client, backend, pi):
    response = client.post(URL, data="{oops", content_type="application/json", headers=headers())
    assert response.status_code == 400


def test_wrong_content_type_is_rejected(client, backend, pi):
    response = client.post(URL, data="weight=5", content_type="text/plain", headers=headers())
    assert response.status_code == 415


def test_oversized_body_is_rejected(make_app, backend, pi):
    client = make_app(MAX_CONTENT_LENGTH=200).test_client()
    response = client.post(URL, json=body(1, 3000, backend.clock, heartbeat=False) | {"x": "y" * 500}, headers=headers())
    assert response.status_code == 413


def test_wrong_method_is_rejected(client, backend, pi):
    assert client.get(URL, headers=headers()).status_code == 405


# ---- per-device weight limit -----------------------------------------------------
def test_weight_above_the_devices_limit_is_a_422_and_is_not_stored(client, backend, pi):
    pi.devices[1]["max_weight_g"] = "6000"
    response = send(client, backend, body(1, 6000.01, backend.clock))
    assert response.status_code == 422
    assert response.get_json()["error"]["code"] == "weight_out_of_range"
    assert pi.weights == []


def test_weight_exactly_at_the_limit_is_accepted(client, backend, pi):
    pi.devices[1]["max_weight_g"] = "6000"
    assert send(client, backend, body(1, 6000, backend.clock)).status_code == 201


def test_a_rejected_weight_does_not_use_up_its_sequence_number(client, backend, pi):
    pi.devices[1]["max_weight_g"] = "6000"
    assert send(client, backend, body(5, 9000, backend.clock)).status_code == 422
    assert pi.devices[1]["last_sequence"] == 0
    assert send(client, backend, body(5, 3000, backend.clock)).status_code == 201


def test_out_of_range_weight_is_logged(client, backend, pi, caplog):
    pi.devices[1]["max_weight_g"] = "6000"
    with caplog.at_level("WARNING"):
        send(client, backend, body(1, 9000, backend.clock))
    assert "Out-of-range weight" in caplog.text


# ---- replay and duplicates -------------------------------------------------------
def test_resending_the_same_sequence_is_a_409(client, backend, pi):
    assert send(client, backend, body(1, 3000, backend.clock)).status_code == 201
    response = send(client, backend, body(1, 3000, backend.clock))
    assert response.status_code == 409
    assert response.get_json()["error"]["code"] == "duplicate_sequence"
    assert len(pi.weights) == 1


def test_an_older_sequence_is_rejected(client, backend, pi):
    send(client, backend, body(10, 3000, backend.clock))
    assert send(client, backend, body(9, 2900, backend.clock)).status_code == 409
    assert len(pi.weights) == 1


def test_higher_sequences_are_accepted_even_with_gaps(client, backend, pi):
    send(client, backend, body(1, 3000, backend.clock))
    assert send(client, backend, body(50, 2900, backend.clock)).status_code == 201
    assert pi.devices[1]["last_sequence"] == 50


def test_an_exact_replay_of_a_captured_request_is_rejected(client, backend, pi):
    captured = body(3, 3000, backend.clock)
    assert send(client, backend, captured).status_code == 201
    assert send(client, backend, captured).status_code == 409
    assert len(pi.weights) == 1


def test_replays_are_logged(client, backend, pi, caplog):
    send(client, backend, body(1, 3000, backend.clock))
    with caplog.at_level("WARNING"):
        send(client, backend, body(1, 3000, backend.clock))
    assert "Duplicate or replayed sequence" in caplog.text


def test_database_unique_rule_is_the_last_line_of_defence(client, backend, pi, monkeypatch):
    """Even if the sequence claim were somehow bypassed, the unique key stops a duplicate."""
    send(client, backend, body(1, 3000, backend.clock))
    monkeypatch.setattr(pi, "claim_sequence", lambda *args, **kwargs: True)
    from app.repositories import device_repo

    monkeypatch.setattr(device_repo, "claim_sequence", pi.claim_sequence)
    response = send(client, backend, body(1, 3000, backend.clock))
    assert response.status_code == 409
    assert len(pi.weights) == 1


def test_a_failed_insert_also_undoes_the_sequence_claim(client, backend, pi, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("disk full")

    from app.repositories import weight_repo

    monkeypatch.setattr(weight_repo, "insert_weight_record", broken)
    assert send(client, backend, body(4, 3000, backend.clock)).status_code == 500
    assert pi.devices[1]["last_sequence"] == 0  # the Pi can retry the same sequence


def test_sequences_are_tracked_per_device(client, backend, pi):
    pi.add_device(code="tray-pi-02", token="u" * 43)
    send(client, backend, body(5, 3000, backend.clock))
    other = send(client, backend, body(5, 3000, backend.clock), hdrs=headers("tray-pi-02", "u" * 43))
    assert other.status_code == 201


# ---- failures --------------------------------------------------------------------
def test_database_outage_is_a_503_without_details(client, backend, pi, monkeypatch):
    def down(*args, **kwargs):
        raise DatabaseUnavailableError("mysql: access denied for user buffet_app")

    from app.repositories import device_repo

    monkeypatch.setattr(device_repo, "claim_sequence", down)
    response = send(client, backend, body(1, 3000, backend.clock))
    assert response.status_code == 503
    assert "buffet_app" not in response.get_data(as_text=True)


def test_database_outage_during_authentication_is_a_503(client, backend, pi, monkeypatch):
    def down(*args, **kwargs):
        raise DatabaseUnavailableError("down")

    from app.repositories import device_repo

    monkeypatch.setattr(device_repo, "get_by_code", down)
    assert send(client, backend).status_code == 503


def test_unexpected_error_is_a_generic_500(client, backend, pi, monkeypatch):
    from app.services import weight_service

    def boom(*args, **kwargs):
        raise RuntimeError("secret-internal-detail")

    monkeypatch.setattr(weight_service, "calculate_net_and_percent", boom)
    response = send(client, backend, body(1, 3000, backend.clock))
    assert response.status_code == 500
    assert "secret-internal-detail" not in response.get_data(as_text=True)


def test_response_never_contains_the_token_hash(client, backend, pi):
    text = send(client, backend, body(1, 3000, backend.clock)).get_data(as_text=True)
    assert pi.devices[1]["token_hash"] not in text
