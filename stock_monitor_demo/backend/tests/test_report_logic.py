"""Report maths and period parsing, without any database or HTTP."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from app.api.serializers import report_json
from app.exceptions import ApiError
from app.repositories.report_repo import (
    ConsumptionRow,
    CustomerBucketRow,
    CycleRow,
    FoodName,
    PreparationBucketRow,
    PreparationFoodRow,
    WasteBucketRow,
    WasteFoodRow,
)
from app.schemas.report_schema import parse_day_period, parse_month_period
from app.services import report_service as rs

D = Decimal
TOKYO = ZoneInfo("Asia/Tokyo")
YANGON = ZoneInfo("Asia/Yangon")  # UTC+6:30
NOW = datetime(2026, 11, 29, 12, 0, 0)  # 21:00 on the 29th in Tokyo


def day_period(frm, to, zone=TOKYO, now=NOW):
    return parse_day_period({"from": frm, "to": to}, zone=zone, now_utc=now)


def fields(error: ApiError) -> dict:
    return error.details["fields"]


# ---- period parsing ---------------------------------------------------------------------------
def test_default_period_is_the_last_seven_local_days():
    period = parse_day_period({}, zone=TOKYO, now_utc=NOW)
    assert (period.start_date, period.end_date, period.days) == (date(2026, 11, 23), date(2026, 11, 29), 7)
    # Tokyo midnight is 15:00 UTC of the day before.
    assert period.start_utc == datetime(2026, 11, 22, 15, 0)
    assert period.end_utc == datetime(2026, 11, 29, 15, 0)
    assert period.timezone == "Asia/Tokyo"


def test_today_follows_the_local_clock_not_utc():
    late = datetime(2026, 11, 29, 16, 0)  # already the 30th in Tokyo
    assert parse_day_period({}, zone=TOKYO, now_utc=late).end_date == date(2026, 11, 30)
    assert parse_day_period({}, zone=ZoneInfo("UTC"), now_utc=late).end_date == date(2026, 11, 29)


def test_explicit_period_is_inclusive_of_both_days():
    period = day_period("2026-11-01", "2026-11-03")
    assert period.days == 3
    assert period.start_utc == datetime(2026, 10, 31, 15, 0)
    assert period.end_utc == datetime(2026, 11, 3, 15, 0)


def test_daylight_saving_day_is_23_hours_long():
    new_york = ZoneInfo("America/New_York")
    period = day_period("2026-03-08", "2026-03-08", zone=new_york)
    assert period.start_utc == datetime(2026, 3, 8, 5, 0)
    assert period.end_utc == datetime(2026, 3, 9, 4, 0)


def test_only_from_or_only_to_is_accepted():
    assert parse_day_period({"to": "2026-11-10"}, zone=TOKYO, now_utc=NOW).start_date == date(2026, 11, 4)
    assert parse_day_period({"from": "2026-11-20"}, zone=TOKYO, now_utc=NOW).days == 10


@pytest.mark.parametrize(
    "bad",
    ["", "yesterday", "2026-1-1", "2026/11/01", "2026-11-01 ", " 2026-11-01", "2026-11-31",
     "2026-02-30", "2019-12-31", "2026-11-30", "２０２６-11-01", "2026-11-01T00:00:00",
     "20261101", "-2026-11-01", "2026-11-01\n"],
)
def test_bad_dates_are_rejected(bad):
    with pytest.raises(ApiError) as caught:
        parse_day_period({"from": bad}, zone=TOKYO, now_utc=NOW)
    assert "from" in fields(caught.value)


def test_a_future_end_is_rejected():
    with pytest.raises(ApiError) as caught:
        parse_day_period({"to": "2026-11-30"}, zone=TOKYO, now_utc=NOW)
    assert "to" in fields(caught.value)


def test_from_after_to_is_rejected():
    with pytest.raises(ApiError) as caught:
        day_period("2026-11-10", "2026-11-09")
    assert "from" in fields(caught.value)


def test_period_length_limit():
    assert day_period("2026-08-29", "2026-11-29").days == 93
    with pytest.raises(ApiError) as caught:
        day_period("2026-08-28", "2026-11-29")
    assert "93 days" in fields(caught.value)["from"]


def test_unknown_parameters_are_rejected_unless_allowed():
    with pytest.raises(ApiError) as caught:
        parse_day_period({"from": "2026-11-01", "evil": "1"}, zone=TOKYO, now_utc=NOW)
    assert "query" in fields(caught.value)
    assert parse_day_period({"limit": "5"}, zone=TOKYO, now_utc=NOW, extra_params=("limit",))


def test_month_period_defaults_to_six_months_including_this_one():
    period = parse_month_period({}, zone=TOKYO, now_utc=NOW)
    assert (period.start_date, period.end_date) == (date(2026, 6, 1), date(2026, 11, 30))
    assert period.start_utc == datetime(2026, 5, 31, 15, 0)
    assert period.end_utc == datetime(2026, 11, 30, 15, 0)


def test_month_period_covers_whole_months_across_a_year_end():
    period = parse_month_period({"from": "2025-11", "to": "2026-02"}, zone=TOKYO, now_utc=NOW)
    assert (period.start_date, period.end_date) == (date(2025, 11, 1), date(2026, 2, 28))


@pytest.mark.parametrize("bad", ["2026-13", "2026-00", "2026-1", "2026-12", "2019-12", "2026-11-01", "x"])
def test_bad_months_are_rejected(bad):
    with pytest.raises(ApiError):
        parse_month_period({"to": bad}, zone=TOKYO, now_utc=NOW)


def test_month_period_length_limit():
    assert parse_month_period({"from": "2024-12"}, zone=TOKYO, now_utc=NOW)
    with pytest.raises(ApiError) as caught:
        parse_month_period({"from": "2024-11"}, zone=TOKYO, now_utc=NOW)
    assert "24 months" in fields(caught.value)["from"]
    with pytest.raises(ApiError):
        parse_month_period({"from": "2026-11", "to": "2026-10"}, zone=TOKYO, now_utc=NOW)


# ---- per-dish summary --------------------------------------------------------------------------
def at(hour, minute=0, day=10):
    return datetime(2026, 11, day, hour, minute)


def build_summary():
    foods = [
        FoodName(1, "Fried rice", False),
        FoodName(2, "Curry", False),
        FoodName(3, "Retired idle", True),
        FoodName(4, "Retired busy", True),
        FoodName(5, "New dish", False),
    ]
    consumption = [
        ConsumptionRow(1, at(1), D("300")),
        ConsumptionRow(1, at(2), D("200.005")),
        ConsumptionRow(2, at(2), D("800")),
        ConsumptionRow(4, at(2), D("100")),
    ]
    preparation = [
        PreparationFoodRow(1, "initial", 1, D("4000")),
        PreparationFoodRow(1, "refill", 2, D("1500")),
        PreparationFoodRow(2, "initial", 1, D("2000")),
    ]
    waste = [WasteFoodRow(1, 1, D("500"), D("275"))]
    cycles = [
        CycleRow(1, at(1), at(2, 30)),  # 90 min
        CycleRow(1, at(5), at(6)),  # 60 min
        CycleRow(1, at(9), None),  # never reached the level
        CycleRow(2, at(1), at(1, 30)),  # 30 min
    ]
    return rs.assemble_summary(day_period("2026-11-10", "2026-11-10"), foods, consumption, preparation, waste, cycles)


def test_summary_per_dish_numbers():
    summary = build_summary()
    rice = next(f for f in summary["foods"] if f["food_id"] == 1)
    assert rice["consumed_g"] == D("500.01")
    assert (rice["initial_g"], rice["refilled_g"], rice["prepared_g"]) == (D("4000.00"), D("1500.00"), D("5500.00"))
    assert rice["refill_count"] == 2
    assert (rice["waste_records"], rice["waste_leftover_g"], rice["waste_discarded_g"]) == (1, D("500.00"), D("275.00"))
    assert rice["discarded_percent_of_prepared"] == D("5.00")
    assert (rice["cycles"], rice["cycles_reaching_refill_level"]) == (3, 2)
    assert rice["average_minutes_to_refill_level"] == D("75.0")


def test_dish_without_data_shows_zeros_and_nulls():
    summary = build_summary()
    new = next(f for f in summary["foods"] if f["food_id"] == 5)
    assert new["consumed_g"] == D("0.00") and new["prepared_g"] == D("0.00")
    assert new["discarded_percent_of_prepared"] is None
    assert new["average_minutes_to_refill_level"] is None


def test_deleted_dishes_appear_only_when_they_have_history():
    ids = [f["food_id"] for f in build_summary()["foods"]]
    assert 4 in ids and 3 not in ids
    assert next(f for f in build_summary()["foods"] if f["food_id"] == 4)["deleted"] is True


def test_rankings():
    rankings = build_summary()["rankings"]
    assert [r["name"] for r in rankings["most_eaten"]] == ["Curry", "Fried rice", "Retired busy"]
    assert [r["name"] for r in rankings["fastest_to_run_out"]] == ["Curry", "Fried rice"]
    assert rankings["fastest_to_run_out"][0]["average_minutes_to_refill_level"] == D("30.0")


def test_totals():
    totals = build_summary()["totals"]
    assert totals["consumed_g"] == D("1400.01")
    assert totals["prepared_g"] == D("7500.00")
    assert totals["refill_count"] == 2
    assert totals["waste_discarded_g"] == D("275.00")
    assert totals["discarded_percent_of_prepared"] == D("3.67")


def test_a_low_reading_not_after_the_start_is_ignored():
    summary = rs.assemble_summary(
        day_period("2026-11-10", "2026-11-10"),
        [FoodName(1, "A", False)],
        [], [PreparationFoodRow(1, "initial", 1, D("100"))], [],
        [CycleRow(1, at(5), at(5)), CycleRow(1, at(6), at(4))],
    )
    food = summary["foods"][0]
    assert food["cycles"] == 2 and food["cycles_reaching_refill_level"] == 0
    assert food["average_minutes_to_refill_level"] is None
    assert summary["rankings"]["fastest_to_run_out"] == []


def test_empty_summary():
    summary = rs.assemble_summary(day_period("2026-11-10", "2026-11-10"), [], [], [], [], [])
    assert summary["foods"] == [] and summary["rankings"] == {"most_eaten": [], "fastest_to_run_out": []}
    assert summary["totals"]["discarded_percent_of_prepared"] is None


def test_ranking_is_limited_to_five():
    foods = [FoodName(i, f"Dish {i}", False) for i in range(1, 9)]
    consumption = [ConsumptionRow(i, at(1), D(i * 10)) for i in range(1, 9)]
    summary = rs.assemble_summary(day_period("2026-11-10", "2026-11-10"), foods, consumption, [], [], [])
    assert [r["food_id"] for r in summary["rankings"]["most_eaten"]] == [8, 7, 6, 5, 4]


# ---- daily -----------------------------------------------------------------------------------------
def test_daily_fills_every_day_with_zeros_and_uses_local_midnight():
    period = day_period("2026-11-01", "2026-11-03")
    daily = rs.assemble_daily(
        period, TOKYO,
        consumption=[
            ConsumptionRow(1, datetime(2026, 11, 1, 14, 30), D("100")),  # 23:30 JST on the 1st
            ConsumptionRow(1, datetime(2026, 11, 1, 15, 0), D("40")),  # 00:00 JST on the 2nd
        ],
        preparation=[
            PreparationBucketRow(datetime(2026, 11, 1, 15, 0), "initial", 1, D("1000")),
            PreparationBucketRow(datetime(2026, 11, 1, 16, 0), "refill", 2, D("500")),
        ],
        waste=[WasteBucketRow(datetime(2026, 11, 2, 12, 0), 1, D("90"), D("30"))],
        customers=[
            CustomerBucketRow(datetime(2026, 11, 2, 3, 0), 10, 12),
            CustomerBucketRow(datetime(2026, 11, 2, 4, 30), 5, 20),
        ],
    )
    days = {entry["date"]: entry for entry in daily["days"]}
    assert list(days) == [date(2026, 11, 1), date(2026, 11, 2), date(2026, 11, 3)]
    assert days[date(2026, 11, 1)]["consumed_g"] == D("100.00")
    assert days[date(2026, 11, 2)]["consumed_g"] == D("40.00")
    assert days[date(2026, 11, 2)]["prepared_g"] == D("1500.00") and days[date(2026, 11, 2)]["refill_count"] == 2
    assert days[date(2026, 11, 2)]["waste_discarded_g"] == D("30.00")
    assert days[date(2026, 11, 2)]["discarded_percent_of_prepared"] == D("2.00")
    assert (days[date(2026, 11, 2)]["customers_arrived"], days[date(2026, 11, 2)]["peak_current"]) == (15, 20)
    assert days[date(2026, 11, 3)]["consumed_g"] == D("0.00")
    assert days[date(2026, 11, 3)]["discarded_percent_of_prepared"] is None


def test_daily_ignores_rows_outside_the_period():
    daily = rs.assemble_daily(
        day_period("2026-11-01", "2026-11-01"), TOKYO,
        [ConsumptionRow(1, datetime(2026, 12, 25, 0, 0), D("5"))], [], [], [],
    )
    assert daily["days"][0]["consumed_g"] == D("0.00")


def test_daily_with_a_half_hour_time_zone():
    period = day_period("2026-11-01", "2026-11-02", zone=YANGON)
    daily = rs.assemble_daily(
        period, YANGON,
        [ConsumptionRow(1, datetime(2026, 11, 1, 17, 0), D("1")),  # 23:30 local, 1st
         ConsumptionRow(1, datetime(2026, 11, 1, 17, 30), D("2"))],  # 00:00 local, 2nd
        [], [], [],
    )
    assert [e["consumed_g"] for e in daily["days"]] == [D("1.00"), D("2.00")]


# ---- monthly ---------------------------------------------------------------------------------------
def test_monthly_groups_by_local_month_and_fills_empty_months():
    period = parse_month_period({"from": "2026-09", "to": "2026-11"}, zone=TOKYO, now_utc=NOW)
    monthly = rs.assemble_monthly(
        period, TOKYO,
        consumption=[
            ConsumptionRow(1, datetime(2026, 9, 30, 14, 30), D("10")),  # 23:30 JST on 30 Sep
            ConsumptionRow(1, datetime(2026, 9, 30, 15, 0), D("20")),  # 00:00 JST on 1 Oct
            ConsumptionRow(1, datetime(2026, 11, 20, 3, 0), D("5")),
        ],
        preparation=[PreparationBucketRow(datetime(2026, 11, 2, 0, 0), "refill", 3, D("900"))],
        waste=[], customers=[CustomerBucketRow(datetime(2026, 11, 3, 0, 0), 8, 6)],
    )
    months = {m["month"]: m for m in monthly["months"]}
    assert list(months) == ["2026-09", "2026-10", "2026-11"]
    assert (months["2026-09"]["consumed_g"], months["2026-10"]["consumed_g"]) == (D("10.00"), D("20.00"))
    assert months["2026-11"]["consumed_g"] == D("5.00") and months["2026-11"]["refill_count"] == 3
    assert months["2026-11"]["customers_arrived"] == 8


# ---- busy times -----------------------------------------------------------------------------------------
def test_hourly_uses_the_local_hour_and_lists_all_24_hours():
    period = day_period("2026-11-01", "2026-11-07")
    hourly = rs.assemble_hourly(
        period, TOKYO,
        consumption=[
            ConsumptionRow(1, datetime(2026, 11, 3, 3, 0), D("100")),  # 12:00 JST
            ConsumptionRow(2, datetime(2026, 11, 3, 3, 30), D("50")),  # 12:30 JST
            ConsumptionRow(1, datetime(2026, 11, 4, 9, 0), D("30")),  # 18:00 JST
        ],
        customers=[
            CustomerBucketRow(datetime(2026, 11, 3, 9, 0), 20, 25),  # 18:00 JST
            CustomerBucketRow(datetime(2026, 11, 4, 9, 30), 5, 31),  # 18:30 JST
        ],
    )
    hours = {h["hour"]: h for h in hourly["hours"]}
    assert sorted(hours) == list(range(24))
    assert hours[12]["consumed_g"] == D("150.00") and hours[18]["consumed_g"] == D("30.00")
    assert (hours[18]["customers_arrived"], hours[18]["peak_current"]) == (25, 31)
    assert hours[0] == {"hour": 0, "consumed_g": D("0.00"), "customers_arrived": 0, "peak_current": 0}
    assert hourly["busiest_hour_by_consumption"] == 12 and hourly["busiest_hour_by_arrivals"] == 18
    assert hourly["period"]["days"] == 7


def test_hourly_with_no_activity_has_no_busiest_hour():
    hourly = rs.assemble_hourly(day_period("2026-11-01", "2026-11-01"), TOKYO, [], [])
    assert hourly["busiest_hour_by_consumption"] is None and hourly["busiest_hour_by_arrivals"] is None


# ---- JSON conversion ------------------------------------------------------------------------------------------
def test_report_json_converts_numbers_and_dates():
    data = {"a": D("1.50"), "b": [date(2026, 11, 1), {"c": D("0.00")}], "d": None, "e": "x", "f": 3, "g": True}
    assert report_json(data) == {"a": 1.5, "b": ["2026-11-01", {"c": 0.0}], "d": None, "e": "x", "f": 3, "g": True}


def test_report_json_keeps_datetimes_for_the_caller():
    moment = datetime(2026, 11, 1, 1, 2, 3)
    assert report_json(moment) is moment
