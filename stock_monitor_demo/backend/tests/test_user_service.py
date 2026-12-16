"""Creating staff accounts."""

from __future__ import annotations

import pytest

from app.exceptions import ApiError
from app.security import passwords
from app.services import user_service

PASSWORD = "correct-horse-battery-9"


def create(login_id="manager01", password=PASSWORD, role="manager", **kwargs):
    return user_service.create_user(
        login_id,
        password,
        role,
        created_by_user_id=kwargs.get("created_by_user_id"),
        client_ip="203.0.113.9",
    )


def test_creates_an_account_with_an_argon2id_hash(backend):
    user_id = create()
    row = backend.store.rows[user_id]
    assert row["role"] == "manager"
    assert row["password_hash"].startswith("$argon2id$")
    assert PASSWORD not in row["password_hash"]
    assert passwords.verify_password(row["password_hash"], PASSWORD)


def test_creation_is_audited_without_the_password(backend):
    user_id = create(created_by_user_id=1)
    entry = backend.audit.entries[-1]
    assert entry["action"] == "user_created"
    assert entry["entity_id"] == user_id
    assert entry["user_id"] == 1
    assert PASSWORD not in str(backend.audit.entries)


def test_duplicate_login_id_is_a_409(backend):
    create()
    with pytest.raises(ApiError) as error:
        create(login_id="MANAGER01")
    assert error.value.status == 409
    assert error.value.code == "login_id_taken"


@pytest.mark.parametrize(
    ("kwargs", "field"),
    [
        ({"login_id": "a"}, "login_id"),
        ({"login_id": "bad id!"}, "login_id"),
        ({"role": "admin"}, "role"),
        ({"password": "short"}, "password"),
        ({"password": "aaaaaaaaaaaa"}, "password"),
        ({"password": "xxmanager01xx-pass"}, "password"),
    ],
)
def test_invalid_input_is_a_400_naming_the_field(backend, kwargs, field):
    with pytest.raises(ApiError) as error:
        create(**kwargs)
    assert error.value.status == 400
    assert field in error.value.details["fields"]
    assert backend.store.rows == {}


def test_created_account_can_log_in_through_the_api(client, backend):
    create(login_id="chef01", role="chef")
    response = client.post(
        "/api/v1/auth/login", json={"login_id": "chef01", "password": PASSWORD}
    )
    assert response.status_code == 200
    assert response.get_json()["redirect"] == "/chef"
