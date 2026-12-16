"""Sensor-related configuration."""

from __future__ import annotations

import pytest

from app.config import ConfigError, get_config


def test_sensor_defaults():
    config = get_config("development")
    assert config.SENSOR_RATE_LIMIT == "120 per minute"
    assert config.SENSOR_AUTH_FAILURE_LIMIT == "10 per minute"
    assert config.SENSOR_MAX_FUTURE_SECONDS == 120
    assert config.SENSOR_MAX_AGE_DAYS == 30


def test_sensor_settings_can_be_changed(monkeypatch):
    monkeypatch.setenv("SENSOR_MAX_AGE_DAYS", "7")
    assert get_config("development").SENSOR_MAX_AGE_DAYS == 7


@pytest.mark.parametrize(
    ("name", "value"),
    [("SENSOR_MAX_FUTURE_SECONDS", "-1"), ("SENSOR_MAX_FUTURE_SECONDS", "99999"), ("SENSOR_MAX_AGE_DAYS", "0")],
)
def test_unsafe_sensor_settings_are_rejected(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ConfigError, match=name):
        get_config("development")
