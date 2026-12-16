"""Pure logic: status rules, percent, validators and configuration."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from app.config import ConfigError, get_config
from app.exceptions import ApiError
from app.repositories.food_repo import FoodView
from app.schemas.common import (
    has_unsafe_characters,
    read_decimal,
    read_display_text,
    read_paging,
    read_utc_datetime,
)
from app.services import food_service
from app.services.weight_service import percent_of_baseline

D = Decimal
NOW = datetime(2026, 12, 1, 9, 0, 0)


# ---- status -----------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("percent", "expected"),
    [
        (None, "no_data"),
        (D("100"), "normal"),
        (D("50.01"), "normal"),
        (D("50"), "low"),
        (D("30.01"), "low"),
        (D("30"), "refill_required"),
        (D("0"), "refill_required"),
    ],
)
def test_status_boundaries(percent, expected):
    assert food_service.compute_status(percent, D("50"), D("30")) == expected


@pytest.mark.parametrize(
    ("net", "baseline", "expected"),
    [
        (D("2000"), D("4000"), D("50.00")),
        (D("1"), D("3"), D("33.33")),
        (D("0"), D("4000"), D("0.00")),
        (D("5000"), D("4000"), D("125.00")),
        (D("10"), D("0"), None),
        (D("999999"), D("1"), D("9999.99")),
    ],
)
def test_percent_of_baseline(net, baseline, expected):
    assert percent_of_baseline(net, baseline) == expected


def _view(**overrides):
    values = dict(
        id=1, name="A", current_baseline_g=D("1000"), low_threshold_percent=D("50"),
        refill_threshold_percent=D("30"), device_code="tray-pi-01", tray_tare_g=D("0"),
        max_weight_g=D("9000"), last_seen_at=NOW - timedelta(seconds=30),
        latest_net_weight_g=D("250"), latest_measured_at=NOW, latest_received_at=NOW,
    )
    values.update(overrides)
    return FoodView(**values)


def test_state_combines_percent_status_and_device():
    state = food_service.build_state(_view(), NOW, 150)
    assert (state.remaining_percent, state.status, state.alert) == (D("25.00"), "refill_required", True)
    assert state.device.online is True and state.device.reading_age_seconds == 30


def test_device_with_no_heartbeat_ever_is_offline():
    state = food_service.build_state(_view(last_seen_at=None), NOW, 150)
    assert state.device.online is False and state.device.reading_age_seconds is None


def test_clock_skew_never_gives_a_negative_age():
    state = food_service.build_state(_view(last_seen_at=NOW + timedelta(seconds=5)), NOW, 150)
    assert state.device.reading_age_seconds == 0


# ---- validators -------------------------------------------------------------------------
@pytest.mark.parametrize("text", ["abc", "チャーハン", "ထမင်းကြော်", "Crème"])
def test_normal_text_is_safe(text):
    assert has_unsafe_characters(text) is False


@pytest.mark.parametrize("text", ["a\nb", "a\x00b", "a‮b", "a⁦b", "a\ud800b", "ab", "a b"])
def test_dangerous_text_is_unsafe(text):
    assert has_unsafe_characters(text) is True


def test_display_text_optional_blank_is_none():
    errors = {}
    assert read_display_text({"n": "  "}, "n", errors, min_length=0, max_length=5, required=False) is None
    assert read_display_text({}, "n", errors, min_length=0, max_length=5, required=False) is None
    assert errors == {}


def test_display_text_length_is_checked_after_trimming():
    errors = {}
    assert read_display_text({"n": "  abc  "}, "n", errors, min_length=1, max_length=3) == "abc"
    assert errors == {}


@pytest.mark.parametrize(
    ("value", "ok"),
    [(1, True), (0.01, True), (100000, True), (0, False), (-1, False), (100000.01, False),
     (0.004, False), (float("nan"), False), (float("inf"), False), ("5", False), (True, False),
     (None, False), ([1], False), (10**400, False)],
)
def test_read_decimal_range_and_type(value, ok):
    errors = {}
    result = read_decimal({"w": value}, "w", errors, low=0, high=100000)
    assert (result is not None) is ok
    assert ("w" in errors) is (not ok)


def test_read_decimal_rounds_to_hundredths_and_can_include_the_minimum():
    errors = {}
    assert read_decimal({"w": 1.005}, "w", errors, low=0, high=10) == D("1.01")
    assert read_decimal({"w": 0}, "w", errors, low=0, high=10, low_inclusive=True) == D("0.00")
    assert errors == {}


def test_read_decimal_optional_missing_is_none_without_error():
    errors = {}
    assert read_decimal({}, "w", errors, low=0, high=10, required=False) is None
    assert errors == {}


def test_paging_defaults_and_limits():
    assert read_paging({}) == (50, 0)
    assert read_paging({"limit": "200", "offset": "100000"}) == (200, 100000)
    for bad in ({"limit": "0"}, {"limit": "201"}, {"offset": "-1"}, {"limit": "1e2"}, {"offset": " 1"}):
        with pytest.raises(ApiError):
            read_paging(bad)


def test_utc_datetime_conversion_and_range():
    errors = {}
    earliest, latest = NOW - timedelta(days=1), NOW + timedelta(days=5)
    got = read_utc_datetime({"t": "2026-12-01T18:30:00+09:00"}, "t", errors, earliest=earliest, latest=latest)
    assert got == datetime(2026, 12, 1, 9, 30, 0) and errors == {}
    for bad in ("2026-12-01T18:30:00", "nope", 5, "2020-01-01T00:00:00Z", "x" * 41):
        errors = {}
        assert read_utc_datetime({"t": bad}, "t", errors, earliest=earliest, latest=latest) is None
        assert "t" in errors
    assert read_utc_datetime({}, "t", {}, earliest=earliest, latest=latest) is None


# ---- configuration ----------------------------------------------------------------------
def test_dashboard_settings_defaults():
    config = get_config("development")
    assert (config.DEVICE_OFFLINE_SECONDS, config.REFILL_LOOKBACK_MINUTES) == (150, 10)


def test_dashboard_settings_from_environment(monkeypatch):
    monkeypatch.setenv("DEVICE_OFFLINE_SECONDS", "300")
    monkeypatch.setenv("REFILL_LOOKBACK_MINUTES", "20")
    config = get_config("development")
    assert (config.DEVICE_OFFLINE_SECONDS, config.REFILL_LOOKBACK_MINUTES) == (300, 20)


@pytest.mark.parametrize(
    ("name", "value"),
    [("DEVICE_OFFLINE_SECONDS", "5"), ("DEVICE_OFFLINE_SECONDS", "99999"),
     ("REFILL_LOOKBACK_MINUTES", "0"), ("REFILL_LOOKBACK_MINUTES", "soon")],
)
def test_unsafe_dashboard_settings_are_rejected(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ConfigError, match=name):
        get_config("development")
