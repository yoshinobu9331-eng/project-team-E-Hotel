"""Manager reports: what was eaten, prepared, refilled and wasted, and when people came.

How the numbers are worked out (read this before trusting a graph):

* **Eaten (consumed_g)** is an ESTIMATE: the sum of weight DROPS between two
  consecutive readings of a dish's tray. Increases (a refill) are ignored and a
  drop smaller than ``CONSUMPTION_MIN_DROP_G`` is treated as sensor noise. Food
  that staff take off the tray (for example when clearing it) also looks like a
  drop, so record that loss in the waste records, which are reported separately.
* **Prepared** is the sum of ``amount_g`` of the first preparation and every refill.
* **Minutes to refill level** is the time from a preparation to the first
  reading at or below the dish's refill percent. A SHORTER time means the dish
  runs out faster.
* **Arrivals** are walk-ins plus reservation check-ins. **Peak** is the highest
  number of people inside at once.
* Hours, days and months are LOCAL (``REPORT_TIMEZONE``); the database is UTC.

The ``assemble_*`` functions are pure (no database) so they can be tested exactly.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from zoneinfo import ZoneInfo

from app.repositories import db, report_repo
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
from app.schemas.report_schema import Period, add_months

ZERO = Decimal("0")
_CENT = Decimal("0.01")
_TENTH = Decimal("0.1")
RANKING_SIZE = 5


@dataclass(frozen=True)
class ReportSettings:
    zone: ZoneInfo
    min_drop_g: Decimal


@dataclass(frozen=True)
class HistoryPage:
    items: list[Any]
    has_more: bool


def _q(value: Decimal) -> Decimal:
    return value.quantize(_CENT, ROUND_HALF_UP)


def _percent(part: Decimal, whole: Decimal) -> Decimal | None:
    if whole <= 0:
        return None
    return _q(part / whole * 100)


def _local(bucket: datetime, zone: ZoneInfo) -> datetime:
    """A naive-UTC bucket start as a local (aware) datetime."""
    return bucket.replace(tzinfo=timezone.utc).astimezone(zone)


# ---- summary (per dish) --------------------------------------------------------------------
def assemble_summary(
    period: Period,
    foods: Iterable[FoodName],
    consumption: Iterable[ConsumptionRow],
    preparation: Iterable[PreparationFoodRow],
    waste: Iterable[WasteFoodRow],
    cycles: Iterable[CycleRow],
) -> dict[str, Any]:
    consumed: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for row in consumption:
        consumed[row.food_id] += row.grams

    initial: dict[int, Decimal] = defaultdict(lambda: ZERO)
    refilled: dict[int, Decimal] = defaultdict(lambda: ZERO)
    refill_count: dict[int, int] = defaultdict(int)
    for prep in preparation:
        if prep.record_type == "initial":
            initial[prep.food_id] += prep.grams
        else:
            refilled[prep.food_id] += prep.grams
            refill_count[prep.food_id] += prep.records

    wasted: dict[int, WasteFoodRow] = {row.food_id: row for row in waste}

    cycles_total: dict[int, int] = defaultdict(int)
    minutes: dict[int, list[Decimal]] = defaultdict(list)
    for cycle in cycles:
        cycles_total[cycle.food_id] += 1
        if cycle.low_at is not None and cycle.low_at > cycle.started_at:
            minutes[cycle.food_id].append(
                Decimal((cycle.low_at - cycle.started_at).total_seconds()) / 60
            )

    active_ids = set(consumed) | set(initial) | set(refilled) | set(wasted) | set(cycles_total)
    rows: list[dict[str, Any]] = []
    for food in foods:
        if food.deleted and food.id not in active_ids:
            continue
        prepared = initial[food.id] + refilled[food.id]
        loss = wasted.get(food.id)
        discarded = loss.discarded_g if loss else ZERO
        samples = minutes.get(food.id, [])
        average = (sum(samples, ZERO) / len(samples)).quantize(_TENTH, ROUND_HALF_UP) if samples else None
        rows.append(
            {
                "food_id": food.id,
                "name": food.name,
                "deleted": food.deleted,
                "consumed_g": _q(consumed[food.id]),
                "prepared_g": _q(prepared),
                "initial_g": _q(initial[food.id]),
                "refilled_g": _q(refilled[food.id]),
                "refill_count": refill_count[food.id],
                "waste_records": loss.records if loss else 0,
                "waste_leftover_g": _q(loss.leftover_g) if loss else _q(ZERO),
                "waste_discarded_g": _q(discarded),
                "discarded_percent_of_prepared": _percent(discarded, prepared),
                "cycles": cycles_total[food.id],
                "cycles_reaching_refill_level": len(samples),
                "average_minutes_to_refill_level": average,
            }
        )

    most_eaten = sorted(
        (r for r in rows if r["consumed_g"] > 0), key=lambda r: (-r["consumed_g"], r["name"])
    )[:RANKING_SIZE]
    fastest = sorted(
        (r for r in rows if r["average_minutes_to_refill_level"] is not None),
        key=lambda r: (r["average_minutes_to_refill_level"], r["name"]),
    )[:RANKING_SIZE]

    total_prepared = sum((r["prepared_g"] for r in rows), ZERO)
    total_discarded = sum((r["waste_discarded_g"] for r in rows), ZERO)
    return {
        "period": _period_json(period),
        "foods": rows,
        "rankings": {
            "most_eaten": [
                {"food_id": r["food_id"], "name": r["name"], "consumed_g": r["consumed_g"]}
                for r in most_eaten
            ],
            "fastest_to_run_out": [
                {
                    "food_id": r["food_id"],
                    "name": r["name"],
                    "average_minutes_to_refill_level": r["average_minutes_to_refill_level"],
                }
                for r in fastest
            ],
        },
        "totals": {
            "consumed_g": _q(sum((r["consumed_g"] for r in rows), ZERO)),
            "prepared_g": _q(total_prepared),
            "refill_count": sum(r["refill_count"] for r in rows),
            "waste_leftover_g": _q(sum((r["waste_leftover_g"] for r in rows), ZERO)),
            "waste_discarded_g": _q(total_discarded),
            "discarded_percent_of_prepared": _percent(total_discarded, total_prepared),
        },
    }


def _period_json(period: Period) -> dict[str, Any]:
    return {
        "from": period.start_date,
        "to": period.end_date,
        "days": period.days,
        "timezone": period.timezone,
    }


# ---- time series (daily / monthly) -------------------------------------------------------------
def _empty_bucket() -> dict[str, Any]:
    return {
        "consumed_g": ZERO,
        "prepared_g": ZERO,
        "refill_count": 0,
        "waste_leftover_g": ZERO,
        "waste_discarded_g": ZERO,
        "customers_arrived": 0,
        "peak_current": 0,
    }


def _fill(
    buckets: dict[Any, dict[str, Any]],
    key_of: Callable[[datetime], Any],
    consumption: Iterable[ConsumptionRow],
    preparation: Iterable[PreparationBucketRow],
    waste: Iterable[WasteBucketRow],
    customers: Iterable[CustomerBucketRow],
    zone: ZoneInfo,
) -> None:
    def target(bucket: datetime) -> dict[str, Any] | None:
        return buckets.get(key_of(_local(bucket, zone)))

    for c in consumption:
        if (slot := target(c.bucket)) is not None:
            slot["consumed_g"] += c.grams
    for p in preparation:
        if (slot := target(p.bucket)) is not None:
            slot["prepared_g"] += p.grams
            if p.record_type == "refill":
                slot["refill_count"] += p.records
    for w in waste:
        if (slot := target(w.bucket)) is not None:
            slot["waste_leftover_g"] += w.leftover_g
            slot["waste_discarded_g"] += w.discarded_g
    for k in customers:
        if (slot := target(k.bucket)) is not None:
            slot["customers_arrived"] += k.arrivals
            slot["peak_current"] = max(slot["peak_current"], k.peak_current)


def _finish(slot: dict[str, Any]) -> dict[str, Any]:
    done = dict(slot)
    for name in ("consumed_g", "prepared_g", "waste_leftover_g", "waste_discarded_g"):
        done[name] = _q(done[name])
    done["discarded_percent_of_prepared"] = _percent(slot["waste_discarded_g"], slot["prepared_g"])
    return done


def assemble_daily(
    period: Period,
    zone: ZoneInfo,
    consumption: Iterable[ConsumptionRow],
    preparation: Iterable[PreparationBucketRow],
    waste: Iterable[WasteBucketRow],
    customers: Iterable[CustomerBucketRow],
) -> dict[str, Any]:
    """One entry per local day in the period, zeros included (ready for a chart)."""
    buckets: dict[date, dict[str, Any]] = {
        period.start_date + timedelta(days=offset): _empty_bucket() for offset in range(period.days)
    }
    _fill(buckets, lambda moment: moment.date(), consumption, preparation, waste, customers, zone)
    return {
        "period": _period_json(period),
        "days": [{"date": day, **_finish(slot)} for day, slot in sorted(buckets.items())],
    }


def assemble_monthly(
    period: Period,
    zone: ZoneInfo,
    consumption: Iterable[ConsumptionRow],
    preparation: Iterable[PreparationBucketRow],
    waste: Iterable[WasteBucketRow],
    customers: Iterable[CustomerBucketRow],
) -> dict[str, Any]:
    """One entry per local month in the period, zeros included."""
    buckets: dict[date, dict[str, Any]] = {}
    month = period.start_date.replace(day=1)
    while month <= period.end_date:
        buckets[month] = _empty_bucket()
        month = add_months(month, 1)
    _fill(
        buckets, lambda moment: moment.date().replace(day=1),
        consumption, preparation, waste, customers, zone,
    )
    return {
        "period": _period_json(period),
        "months": [
            {"month": f"{first.year:04d}-{first.month:02d}", **_finish(slot)}
            for first, slot in sorted(buckets.items())
        ],
    }


# ---- busy times (hour of day) ------------------------------------------------------------------
def assemble_hourly(
    period: Period,
    zone: ZoneInfo,
    consumption: Iterable[ConsumptionRow],
    customers: Iterable[CustomerBucketRow],
) -> dict[str, Any]:
    """Totals for each local hour of the day (0-23) over the whole period.

    Divide by ``period.days`` for an average day. Hours with no activity are
    included as zeros.
    """
    hours = {hour: {"consumed_g": ZERO, "customers_arrived": 0, "peak_current": 0} for hour in range(24)}
    for c in consumption:
        hours[_local(c.bucket, zone).hour]["consumed_g"] += c.grams
    for k in customers:
        slot = hours[_local(k.bucket, zone).hour]
        slot["customers_arrived"] += k.arrivals
        slot["peak_current"] = max(slot["peak_current"], k.peak_current)

    rows = [
        {
            "hour": hour,
            "consumed_g": _q(slot["consumed_g"]),
            "customers_arrived": slot["customers_arrived"],
            "peak_current": slot["peak_current"],
        }
        for hour, slot in hours.items()
    ]
    busiest_consumption = max(rows, key=lambda r: r["consumed_g"])
    busiest_arrivals = max(rows, key=lambda r: r["customers_arrived"])
    return {
        "period": _period_json(period),
        "hours": rows,
        "busiest_hour_by_consumption": (
            busiest_consumption["hour"] if busiest_consumption["consumed_g"] > 0 else None
        ),
        "busiest_hour_by_arrivals": (
            busiest_arrivals["hour"] if busiest_arrivals["customers_arrived"] > 0 else None
        ),
    }


# ---- database-backed entry points -----------------------------------------------------------------
def get_summary(period: Period, settings: ReportSettings) -> dict[str, Any]:
    with db.get_connection() as connection:
        foods = report_repo.list_foods(connection)
        consumption = report_repo.consumption_by_bucket(
            connection, period.start_utc, period.end_utc, settings.min_drop_g
        )
        preparation = report_repo.preparation_by_food(connection, period.start_utc, period.end_utc)
        waste = report_repo.waste_by_food(connection, period.start_utc, period.end_utc)
        cycles = report_repo.run_out_cycles(connection, period.start_utc, period.end_utc)
    return assemble_summary(period, foods, consumption, preparation, waste, cycles)


def _series_inputs(period: Period, settings: ReportSettings):
    with db.get_connection() as connection:
        return (
            report_repo.consumption_by_bucket(
                connection, period.start_utc, period.end_utc, settings.min_drop_g
            ),
            report_repo.preparation_by_bucket(connection, period.start_utc, period.end_utc),
            report_repo.waste_by_bucket(connection, period.start_utc, period.end_utc),
            report_repo.customers_by_bucket(connection, period.start_utc, period.end_utc),
        )


def get_daily(period: Period, settings: ReportSettings) -> dict[str, Any]:
    return assemble_daily(period, settings.zone, *_series_inputs(period, settings))


def get_monthly(period: Period, settings: ReportSettings) -> dict[str, Any]:
    return assemble_monthly(period, settings.zone, *_series_inputs(period, settings))


def get_hourly(period: Period, settings: ReportSettings) -> dict[str, Any]:
    with db.get_connection() as connection:
        consumption = report_repo.consumption_by_bucket(
            connection, period.start_utc, period.end_utc, settings.min_drop_g
        )
        customers = report_repo.customers_by_bucket(connection, period.start_utc, period.end_utc)
    return assemble_hourly(period, settings.zone, consumption, customers)


def list_refills(period: Period, *, limit: int, offset: int) -> HistoryPage:
    """Preparations and refills of every dish in the period, newest first."""
    with db.get_connection() as connection:
        rows = report_repo.list_preparations(
            connection, period.start_utc, period.end_utc, limit + 1, offset
        )
    return HistoryPage(items=rows[:limit], has_more=len(rows) > limit)


def list_waste(period: Period, *, limit: int, offset: int) -> HistoryPage:
    """Food-loss records of every dish in the period, newest first."""
    with db.get_connection() as connection:
        rows = report_repo.list_waste(
            connection, period.start_utc, period.end_utc, limit + 1, offset
        )
    return HistoryPage(items=rows[:limit], has_more=len(rows) > limit)
