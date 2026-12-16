"""Input validation on the login endpoint (nothing reaches the database unchecked)."""

from __future__ import annotations

import pytest

LOGIN_URL = "/api/v1/auth/login"


def post(client, payload):
    return client.post(LOGIN_URL, json=payload)


def assert_validation_error(response):
    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "validation_error"


def test_missing_fields_are_reported_per_field(client, backend):
    response = post(client, {})
    assert_validation_error(response)
    fields = response.get_json()["error"]["details"]["fields"]
    assert set(fields) == {"login_id", "password"}


@pytest.mark.parametrize(
    "payload",
    [
        {"login_id": 12345, "password": "x"},
        {"login_id": "chef01", "password": 12345},
        {"login_id": ["chef01"], "password": "x"},
        {"login_id": None, "password": "x"},
        {"login_id": "chef01", "password": {"a": 1}},
    ],
)
def test_non_string_values_are_rejected(client, backend, payload):
    assert_validation_error(post(client, payload))
    assert backend.store.lookups_by_login_id == 0


def test_unexpected_fields_are_rejected_without_echoing_them(client, backend):
    response = post(client, {"login_id": "chef01", "password": "x", "is_admin": True})
    assert_validation_error(response)
    assert "is_admin" not in response.get_data(as_text=True)


def test_oversized_password_is_rejected_before_hashing(client, backend):
    assert_validation_error(post(client, {"login_id": "chef01", "password": "x" * 129}))
    assert backend.store.lookups_by_login_id == 0


@pytest.mark.parametrize(
    "login_id",
    [
        "ab",
        "x" * 51,
        "chef 01",
        "chef@01",
        "' OR '1'='1",
        "x'; DROP TABLE users; --",
        "chef\n01",
        "chef01\u0000",
        "chef01;chef02",
        "シェフ０１",
    ],
)
def test_malformed_or_injection_style_ids_never_reach_the_database(client, backend, login_id):
    assert_validation_error(post(client, {"login_id": login_id, "password": "whatever"}))
    assert backend.store.lookups_by_login_id == 0


def test_lone_surrogate_in_password_is_a_400_not_a_500(client, backend):
    response = client.post(
        LOGIN_URL,
        data='{"login_id": "chef01", "password": "\\ud800abc"}',
        content_type="application/json",
    )
    assert_validation_error(response)


def test_json_array_body_is_rejected(client, backend):
    response = client.post(LOGIN_URL, json=["chef01", "password"])
    assert_validation_error(response)


def test_broken_json_is_rejected(client, backend):
    response = client.post(LOGIN_URL, data="{oops", content_type="application/json")
    assert response.status_code == 400


def test_wrong_content_type_is_rejected(client, backend):
    response = client.post(LOGIN_URL, data="login_id=chef01", content_type="text/plain")
    assert response.status_code == 415


def test_oversized_body_is_rejected(make_app, backend):
    client = make_app(MAX_CONTENT_LENGTH=200).test_client()
    response = post(client, {"login_id": "chef01", "password": "p" * 5000})
    assert response.status_code == 413


def test_login_id_surrounding_spaces_are_ignored(client, backend):
    backend.make_user("chef01", "correct-horse-battery-9", "chef")
    response = post(client, {"login_id": "  chef01  ", "password": "correct-horse-battery-9"})
    assert response.status_code == 200
