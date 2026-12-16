"""Login-related configuration."""

from __future__ import annotations

import pytest

from app.config import ConfigError, get_config


def test_login_protection_defaults():
    config = get_config("development")
    assert config.LOGIN_MAX_FAILURES == 5
    assert config.LOGIN_LOCKOUT_MINUTES == 15
    assert config.LOGIN_RATE_LIMIT == "10 per minute;60 per hour"


def test_login_settings_can_be_changed_by_environment(monkeypatch):
    monkeypatch.setenv("LOGIN_MAX_FAILURES", "8")
    monkeypatch.setenv("LOGIN_LOCKOUT_MINUTES", "30")
    config = get_config("development")
    assert config.LOGIN_MAX_FAILURES == 8
    assert config.LOGIN_LOCKOUT_MINUTES == 30


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("LOGIN_MAX_FAILURES", "1"),
        ("LOGIN_MAX_FAILURES", "500"),
        ("LOGIN_LOCKOUT_MINUTES", "0"),
        ("LOGIN_MAX_FAILURES", "five"),
    ],
)
def test_unsafe_login_settings_are_rejected(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ConfigError, match=name):
        get_config("development")
