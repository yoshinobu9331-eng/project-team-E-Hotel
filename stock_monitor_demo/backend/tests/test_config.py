"""Configuration safety rules."""

from __future__ import annotations

import pytest

from app import create_app
from app.config import ConfigError, get_config

STRONG_KEY = "k" * 40


def _production_env(monkeypatch, **extra) -> None:
    values = {
        "SECRET_KEY": STRONG_KEY,
        "DB_HOST": "10.0.0.5",
        "DB_USER": "buffet_app",
        "DB_PASSWORD": "a-long-random-database-password",
    }
    values.update(extra)
    for name, value in values.items():
        monkeypatch.setenv(name, value)


def test_default_environment_is_production(monkeypatch):
    # With nothing set, production's strict checks must apply.
    with pytest.raises(ConfigError, match="SECRET_KEY"):
        get_config()


def test_unknown_environment_name_is_rejected(monkeypatch):
    monkeypatch.setenv("APP_ENV", "staging")
    with pytest.raises(ConfigError, match="APP_ENV"):
        get_config()


def test_production_requires_secret_key(monkeypatch):
    with pytest.raises(ConfigError, match="SECRET_KEY is required"):
        get_config("production")


def test_production_rejects_short_secret_key(monkeypatch):
    _production_env(monkeypatch, SECRET_KEY="short")
    with pytest.raises(ConfigError, match="at least 32"):
        get_config("production")


def test_production_rejects_placeholder_secret_key(monkeypatch):
    _production_env(monkeypatch, SECRET_KEY="CHANGE_ME_generate_a_long_random_value")
    with pytest.raises(ConfigError, match="placeholder"):
        get_config("production")


@pytest.mark.parametrize("missing", ["DB_HOST", "DB_USER", "DB_PASSWORD"])
def test_production_requires_database_settings(monkeypatch, missing):
    _production_env(monkeypatch)
    monkeypatch.delenv(missing)
    with pytest.raises(ConfigError, match=missing):
        get_config("production")


def test_production_rejects_root_database_user(monkeypatch):
    _production_env(monkeypatch, DB_USER="root")
    with pytest.raises(ConfigError, match="not root"):
        get_config("production")


def test_production_rejects_placeholder_database_password(monkeypatch):
    _production_env(monkeypatch, DB_PASSWORD="CHANGE_ME_database_password")
    with pytest.raises(ConfigError, match="DB_PASSWORD"):
        get_config("production")


def test_config_errors_never_contain_secret_values(monkeypatch):
    _production_env(monkeypatch, DB_USER="root", DB_PASSWORD="super-secret-pw-123")
    with pytest.raises(ConfigError) as error:
        get_config("production")
    assert "super-secret-pw-123" not in str(error.value)


def test_valid_production_config_has_secure_defaults(monkeypatch):
    _production_env(monkeypatch)
    config = get_config("production")
    assert config.DEBUG is False
    assert config.SESSION_COOKIE_SECURE is True
    assert config.SESSION_COOKIE_HTTPONLY is True
    assert config.SESSION_COOKIE_SAMESITE == "Lax"
    assert config.ENABLE_HSTS is True
    assert config.MAX_CONTENT_LENGTH == 64 * 1024


def test_secure_cookie_can_be_turned_off_for_http_deployments(monkeypatch):
    _production_env(monkeypatch, SESSION_COOKIE_SECURE="false")
    config = get_config("production")
    assert config.SESSION_COOKIE_SECURE is False
    assert config.ENABLE_HSTS is False


def test_invalid_integer_setting_is_rejected(monkeypatch):
    _production_env(monkeypatch, DB_POOL_SIZE="many")
    with pytest.raises(ConfigError, match="DB_POOL_SIZE"):
        get_config("production")


def test_out_of_range_setting_is_rejected(monkeypatch):
    _production_env(monkeypatch, DB_POOL_SIZE="5000")
    with pytest.raises(ConfigError, match="DB_POOL_SIZE"):
        get_config("production")


def test_invalid_boolean_setting_is_rejected(monkeypatch):
    _production_env(monkeypatch, SESSION_COOKIE_SECURE="maybe")
    with pytest.raises(ConfigError, match="SESSION_COOKIE_SECURE"):
        get_config("production")


def test_invalid_log_level_is_rejected(monkeypatch):
    _production_env(monkeypatch, LOG_LEVEL="LOUD")
    with pytest.raises(ConfigError, match="LOG_LEVEL"):
        get_config("production")


def test_development_generates_a_random_secret_key_when_missing():
    first = get_config("development").SECRET_KEY
    second = get_config("development").SECRET_KEY
    assert len(first) >= 32
    assert first != second


def test_production_app_boots_with_valid_environment(monkeypatch):
    _production_env(monkeypatch)
    monkeypatch.setattr("app.find_dotenv", lambda **kwargs: "")
    application = create_app("production")
    assert application.config["SESSION_COOKIE_SECURE"] is True
    assert application.config["DEBUG"] is False
    # The pool exists but has not connected anywhere yet.
    assert application.extensions["db_pool"] is not None
