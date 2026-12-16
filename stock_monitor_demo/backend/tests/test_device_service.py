"""Registering devices, rotating tokens, and the token primitives."""

from __future__ import annotations

import pytest
from fake_backend import FakeSensorStore

from app.exceptions import ApiError
from app.security import device_tokens
from app.services import device_service


def create(code="tray-pi-01", maximum="20000", tare="500"):
    return device_service.create_device(code, maximum, tare, client_ip="cli")


# ---- tokens ----------------------------------------------------------------------
def test_generated_tokens_are_long_and_unique():
    first, second = device_tokens.generate_token(), device_tokens.generate_token()
    assert first != second
    assert len(first) >= 43


def test_stored_hash_is_not_the_token():
    token = device_tokens.generate_token()
    stored = device_tokens.hash_token(token)
    assert token not in stored
    assert len(stored) == 64


def test_token_comparison():
    token = device_tokens.generate_token()
    stored = device_tokens.hash_token(token)
    assert device_tokens.tokens_match(stored, token) is True
    assert device_tokens.tokens_match(stored, token + "x") is False
    assert device_tokens.tokens_match(stored, "") is False


# ---- create ----------------------------------------------------------------------
def test_create_stores_only_a_hash_and_returns_the_token_once(sensor, backend):
    device = create()
    assert device_tokens.hash_token(device.token) == sensor.devices[device.id]["token_hash"]
    assert device.token not in str(sensor.devices)
    assert device.token not in str(backend.audit.entries)


def test_create_is_audited(sensor, backend):
    device = create()
    entry = backend.audit.entries[-1]
    assert entry["action"] == "device_created"
    assert entry["entity_id"] == device.id


def test_a_newly_created_device_can_authenticate(sensor, backend):
    device = create()
    assert device_service.authenticate_device("tray-pi-01", device.token) is not None


def test_duplicate_device_code_is_a_409(sensor, backend):
    create()
    with pytest.raises(ApiError) as error:
        create()
    assert error.value.status == 409


@pytest.mark.parametrize(
    ("kwargs", "field"),
    [
        ({"code": "a"}, "device_code"),
        ({"code": "bad code!"}, "device_code"),
        ({"maximum": "0"}, "max_weight_g"),
        ({"maximum": "-5"}, "max_weight_g"),
        ({"maximum": "abc"}, "max_weight_g"),
        ({"maximum": "NaN"}, "max_weight_g"),
        ({"maximum": "Infinity"}, "max_weight_g"),
        ({"maximum": "100001"}, "max_weight_g"),
        ({"tare": "-1"}, "tray_tare_g"),
        ({"maximum": "1000", "tare": "1000"}, "tray_tare_g"),
        ({"maximum": "1000", "tare": "2000"}, "tray_tare_g"),
    ],
)
def test_invalid_device_settings_are_rejected(sensor, backend, kwargs, field):
    with pytest.raises(ApiError) as error:
        create(**kwargs)
    assert error.value.status == 400
    assert field in error.value.details["fields"]
    assert sensor.devices == {}


# ---- rotate ----------------------------------------------------------------------
def test_rotating_issues_a_working_token_and_kills_the_old_one(sensor, backend):
    old = create()
    new = device_service.rotate_token("tray-pi-01", client_ip="cli")
    assert new.token != old.token
    assert device_service.authenticate_device("tray-pi-01", old.token) is None
    assert device_service.authenticate_device("tray-pi-01", new.token) is not None
    assert backend.audit.entries[-1]["action"] == "device_token_rotated"


def test_rotating_restarts_the_sequence_counter(sensor, backend):
    create()
    sensor.devices[1]["last_sequence"] = 500
    device_service.rotate_token("tray-pi-01", client_ip="cli")
    assert sensor.devices[1]["last_sequence"] == 0


def test_rotating_an_unknown_device_is_a_404(sensor, backend):
    with pytest.raises(ApiError) as error:
        device_service.rotate_token("ghost", client_ip="cli")
    assert error.value.status == 404


# ---- authentication timing guard -------------------------------------------------
def test_an_unknown_device_still_triggers_a_token_comparison(sensor, backend, monkeypatch):
    calls = []
    real = device_tokens.tokens_match
    monkeypatch.setattr(
        device_tokens, "tokens_match", lambda stored, token: calls.append(stored) or real(stored, token)
    )
    assert device_service.authenticate_device("ghost", "x" * 43) is None
    assert calls == [device_tokens.DUMMY_HASH]
