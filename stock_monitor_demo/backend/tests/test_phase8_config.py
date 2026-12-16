"""Configuration added in Phase 8: report time zone, noise limit, report rate limit."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.config import ConfigError, get_config


def test_defaults():
    config = get_config("development")
    assert config.REPORT_TIMEZONE == "Asia/Tokyo"
    assert config.CONSUMPTION_MIN_DROP_G == Decimal("2")
    assert config.REPORT_RATE_LIMIT == "30 per minute"


def test_values_from_the_environment(monkeypatch):
    monkeypatch.setenv("REPORT_TIMEZONE", "Asia/Yangon")
    monkeypatch.setenv("CONSUMPTION_MIN_DROP_G", "0.5")
    monkeypatch.setenv("REPORT_RATE_LIMIT", "10 per minute")
    config = get_config("development")
    assert config.REPORT_TIMEZONE == "Asia/Yangon"
    assert config.CONSUMPTION_MIN_DROP_G == Decimal("0.5")
    assert config.REPORT_RATE_LIMIT == "10 per minute"


@pytest.mark.parametrize("zone", ["Mars/Base", "tokyo", "../../etc/passwd", "/etc/passwd", "Asia/Kathmandu", ""])
def test_unusable_time_zones_are_rejected(monkeypatch, zone):
    monkeypatch.setenv("REPORT_TIMEZONE", zone)
    if zone == "":
        # An empty value means "not set", so the default applies.
        assert get_config("development").REPORT_TIMEZONE == "Asia/Tokyo"
        return
    with pytest.raises(ConfigError, match="REPORT_TIMEZONE"):
        get_config("development")


@pytest.mark.parametrize("value", ["0", "0.05", "1001", "-1", "nan", "inf", "abc", "1e400"])
def test_unsafe_noise_limits_are_rejected(monkeypatch, value):
    monkeypatch.setenv("CONSUMPTION_MIN_DROP_G", value)
    with pytest.raises(ConfigError, match="CONSUMPTION_MIN_DROP_G"):
        get_config("development")


def test_error_messages_do_not_echo_the_value(monkeypatch):
    monkeypatch.setenv("CONSUMPTION_MIN_DROP_G", "secret-looking-value")
    with pytest.raises(ConfigError) as caught:
        get_config("development")
    assert "secret-looking-value" not in str(caught.value)
