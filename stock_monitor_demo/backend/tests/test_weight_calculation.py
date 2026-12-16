"""The weight and percent arithmetic, and the status thresholds from the requirements."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.services.weight_service import calculate_net_and_percent


def calc(gross, tare, baseline):
    net, percent = calculate_net_and_percent(Decimal(gross), Decimal(tare), Decimal(baseline))
    return str(net), (str(percent) if percent is not None else None)


def test_basic_calculation():
    assert calc("2500", "500", "4000") == ("2000.00", "50.00")


def test_full_tray_is_100_percent():
    assert calc("4500", "500", "4000") == ("4000.00", "100.00")


@pytest.mark.parametrize(
    ("gross", "expected_percent"),
    [("3700", "80.00"), ("2500", "50.00"), ("1700", "30.00")],  # tare 500, baseline 4000
)
def test_the_requirement_examples_80_50_and_30_percent(gross, expected_percent):
    assert calc(gross, "500", "4000")[1] == expected_percent


def test_tray_lighter_than_tare_gives_zero_not_negative():
    assert calc("300", "500", "4000") == ("0.00", "0.00")


def test_a_new_baseline_changes_the_percent_for_the_same_weight():
    """The chef redefines 100% at refill: the same food reads as a different percent."""
    assert calc("2500", "500", "4000")[1] == "50.00"
    assert calc("2500", "500", "2000")[1] == "100.00"


def test_percent_exceeding_100_is_allowed():
    assert calc("5500", "500", "4000")[1] == "125.00"


def test_percent_is_capped_to_fit_the_database_column():
    assert calc("90000", "0", "1")[1] == "9999.99"


def test_zero_baseline_gives_no_percent_instead_of_dividing_by_zero():
    assert calc("2500", "500", "0")[1] is None


def test_rounding_is_half_up_to_two_decimals():
    assert calc("1000.005", "0", "3")[0] == "1000.01"
    assert calc("1", "0", "3")[1] == "33.33"
