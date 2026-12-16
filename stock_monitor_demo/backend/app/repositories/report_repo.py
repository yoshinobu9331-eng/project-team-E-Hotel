"""Read-only SQL for the manager reports.

Every query takes a half-open UTC range ``[start, end)`` as parameters. Time is
grouped into 30-minute buckets in UTC here; the service regroups the buckets
into local hours, days and months (so daylight-saving or any time zone whose
offset is a multiple of 30 minutes is handled in one place, in Python).

The SQL uses MySQL 8 window functions (``LAG``), as the schema already
requires MySQL 8.0.16 or newer. A literal percent sign must be written ``%%``
because the driver formats the statement.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any


def _bucket(column: str) -> str:
    """SQL text that turns a DATETIME into the start of its 30-minute bucket (a string)."""
    return (
        f"DATE_FORMAT(DATE_SUB({column}, INTERVAL MOD(MINUTE({column}), 30) MINUTE), "
        "'%%Y-%%m-%%d %%H:%%i:00')"
    )


def to_datetime(value: Any) -> datetime:
    """A bucket as returned by MySQL (a string) or already a datetime."""
    if isinstance(value, datetime):
        return value
    return datetime.strptime(str(value), "%Y-%m-%d %H:%M:%S")


def _dec(value: Any) -> Decimal:
    return Decimal(value) if value is not None else Decimal("0")


# ---- rows -------------------------------------------------------------------------------
@dataclass(frozen=True)
class FoodName:
    id: int
    name: str
    deleted: bool


@dataclass(frozen=True)
class ConsumptionRow:
    food_id: int
    bucket: datetime
    grams: Decimal


@dataclass(frozen=True)
class PreparationBucketRow:
    bucket: datetime
    record_type: str
    records: int
    grams: Decimal


@dataclass(frozen=True)
class PreparationFoodRow:
    food_id: int
    record_type: str
    records: int
    grams: Decimal


@dataclass(frozen=True)
class WasteBucketRow:
    bucket: datetime
    records: int
    leftover_g: Decimal
    discarded_g: Decimal


@dataclass(frozen=True)
class WasteFoodRow:
    food_id: int
    records: int
    leftover_g: Decimal
    discarded_g: Decimal


@dataclass(frozen=True)
class CustomerBucketRow:
    bucket: datetime
    arrivals: int
    peak_current: int


@dataclass(frozen=True)
class CycleRow:
    """One preparation (initial or refill) and when the dish first reached its refill level."""

    food_id: int
    started_at: datetime
    low_at: datetime | None


@dataclass(frozen=True)
class RefillHistoryRow:
    id: int
    food_id: int
    food_name: str
    record_type: str
    amount_g: Decimal
    weight_before_g: Decimal | None
    baseline_weight_g: Decimal
    note: str | None
    recorded_by: str
    recorded_at: datetime


@dataclass(frozen=True)
class WasteHistoryRow:
    id: int
    food_id: int
    food_name: str
    leftover_g: Decimal
    discarded_g: Decimal
    reason: str
    note: str | None
    recorded_by: str
    recorded_at: datetime


# ---- queries ------------------------------------------------------------------------------
def _fetch(connection: Any, sql: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return list(cursor.fetchall())


def list_foods(connection: Any) -> list[FoodName]:
    """Every dish, including deleted ones (their history still appears in reports)."""
    rows = _fetch(
        connection, "SELECT id, name, deleted_at FROM foods ORDER BY name, id", ()
    )
    return [
        FoodName(id=int(r["id"]), name=r["name"], deleted=r["deleted_at"] is not None)
        for r in rows
    ]


_CONSUMPTION_SQL = (
    "SELECT d.food_id AS food_id, "
    + _bucket("d.measured_at")
    + " AS bucket, SUM(d.drop_g) AS grams FROM ("
    "SELECT w.food_id AS food_id, w.measured_at AS measured_at, "
    "LAG(w.net_weight_g) OVER (PARTITION BY w.food_id ORDER BY w.measured_at, w.id) "
    "- w.net_weight_g AS drop_g "
    "FROM weight_records w "
    "WHERE w.food_id IS NOT NULL AND w.net_weight_g IS NOT NULL "
    "AND w.measured_at >= %s AND w.measured_at < %s"
    ") d WHERE d.drop_g >= %s GROUP BY d.food_id, bucket ORDER BY bucket, d.food_id"
)


def consumption_by_bucket(
    connection: Any, start: datetime, end: datetime, min_drop_g: Decimal
) -> list[ConsumptionRow]:
    """Food eaten, estimated as the sum of weight DROPS between consecutive readings.

    Increases (refills) are ignored, and a drop smaller than ``min_drop_g`` is
    treated as sensor noise. The first reading of the period has no earlier
    reading to compare with, so a drop exactly at the start is not counted.
    """
    rows = _fetch(connection, _CONSUMPTION_SQL, (start, end, min_drop_g))
    return [
        ConsumptionRow(int(r["food_id"]), to_datetime(r["bucket"]), _dec(r["grams"]))
        for r in rows
    ]


_PREP_BUCKET_SQL = (
    "SELECT "
    + _bucket("recorded_at")
    + " AS bucket, record_type, COUNT(*) AS records, SUM(amount_g) AS grams "
    "FROM preparation_records WHERE recorded_at >= %s AND recorded_at < %s "
    "GROUP BY bucket, record_type ORDER BY bucket"
)


def preparation_by_bucket(
    connection: Any, start: datetime, end: datetime
) -> list[PreparationBucketRow]:
    rows = _fetch(connection, _PREP_BUCKET_SQL, (start, end))
    return [
        PreparationBucketRow(
            to_datetime(r["bucket"]), r["record_type"], int(r["records"]), _dec(r["grams"])
        )
        for r in rows
    ]


def preparation_by_food(
    connection: Any, start: datetime, end: datetime
) -> list[PreparationFoodRow]:
    rows = _fetch(
        connection,
        "SELECT food_id, record_type, COUNT(*) AS records, SUM(amount_g) AS grams "
        "FROM preparation_records WHERE recorded_at >= %s AND recorded_at < %s "
        "GROUP BY food_id, record_type ORDER BY food_id",
        (start, end),
    )
    return [
        PreparationFoodRow(int(r["food_id"]), r["record_type"], int(r["records"]), _dec(r["grams"]))
        for r in rows
    ]


_WASTE_BUCKET_SQL = (
    "SELECT "
    + _bucket("recorded_at")
    + " AS bucket, COUNT(*) AS records, SUM(leftover_weight_g) AS leftover_g, "
    "SUM(discarded_weight_g) AS discarded_g "
    "FROM waste_records WHERE recorded_at >= %s AND recorded_at < %s "
    "GROUP BY bucket ORDER BY bucket"
)


def waste_by_bucket(connection: Any, start: datetime, end: datetime) -> list[WasteBucketRow]:
    rows = _fetch(connection, _WASTE_BUCKET_SQL, (start, end))
    return [
        WasteBucketRow(
            to_datetime(r["bucket"]), int(r["records"]), _dec(r["leftover_g"]), _dec(r["discarded_g"])
        )
        for r in rows
    ]


def waste_by_food(connection: Any, start: datetime, end: datetime) -> list[WasteFoodRow]:
    rows = _fetch(
        connection,
        "SELECT food_id, COUNT(*) AS records, SUM(leftover_weight_g) AS leftover_g, "
        "SUM(discarded_weight_g) AS discarded_g FROM waste_records "
        "WHERE recorded_at >= %s AND recorded_at < %s GROUP BY food_id ORDER BY food_id",
        (start, end),
    )
    return [
        WasteFoodRow(int(r["food_id"]), int(r["records"]), _dec(r["leftover_g"]), _dec(r["discarded_g"]))
        for r in rows
    ]


_CUSTOMER_BUCKET_SQL = (
    "SELECT "
    + _bucket("created_at")
    + " AS bucket, "
    "SUM(CASE WHEN event_type IN ('walk_in_arrival', 'reservation_check_in') "
    "THEN party_size ELSE 0 END) AS arrivals, MAX(current_after) AS peak_current "
    "FROM customer_events WHERE created_at >= %s AND created_at < %s "
    "GROUP BY bucket ORDER BY bucket"
)


def customers_by_bucket(
    connection: Any, start: datetime, end: datetime
) -> list[CustomerBucketRow]:
    """People who arrived (walk-ins and reservation check-ins) and the highest headcount."""
    rows = _fetch(connection, _CUSTOMER_BUCKET_SQL, (start, end))
    return [
        CustomerBucketRow(
            to_datetime(r["bucket"]), int(r["arrivals"] or 0), int(r["peak_current"] or 0)
        )
        for r in rows
    ]


_CYCLES_SQL = (
    "SELECT c.food_id AS food_id, c.recorded_at AS started_at, "
    "(SELECT MIN(w.measured_at) FROM weight_records w "
    "WHERE w.food_id = c.food_id AND w.measured_at > c.recorded_at "
    "AND (c.next_at IS NULL OR w.measured_at < c.next_at) "
    "AND w.remaining_percent IS NOT NULL "
    "AND w.remaining_percent <= f.refill_threshold_percent) AS low_at "
    "FROM ("
    "SELECT p.food_id AS food_id, p.recorded_at AS recorded_at, "
    "(SELECT MIN(p2.recorded_at) FROM preparation_records p2 "
    "WHERE p2.food_id = p.food_id AND p2.recorded_at > p.recorded_at) AS next_at "
    "FROM preparation_records p WHERE p.recorded_at >= %s AND p.recorded_at < %s"
    ") c JOIN foods f ON f.id = c.food_id ORDER BY c.food_id, c.recorded_at"
)


def run_out_cycles(connection: Any, start: datetime, end: datetime) -> list[CycleRow]:
    """For each preparation in the period: when did the dish first reach its refill level?

    ``low_at`` is None when it never did before the next preparation (or yet).
    """
    rows = _fetch(connection, _CYCLES_SQL, (start, end))
    return [CycleRow(int(r["food_id"]), r["started_at"], r["low_at"]) for r in rows]


def list_preparations(
    connection: Any, start: datetime, end: datetime, limit: int, offset: int
) -> list[RefillHistoryRow]:
    """Preparations and refills of every dish, newest first (``limit`` and ``offset`` are bound)."""
    rows = _fetch(
        connection,
        "SELECT p.id, p.food_id, f.name AS food_name, p.record_type, p.amount_g, "
        "p.weight_before_g, p.baseline_weight_g, p.note, p.recorded_at, u.login_id "
        "FROM preparation_records p "
        "JOIN foods f ON f.id = p.food_id JOIN users u ON u.id = p.recorded_by "
        "WHERE p.recorded_at >= %s AND p.recorded_at < %s "
        "ORDER BY p.recorded_at DESC, p.id DESC LIMIT %s OFFSET %s",
        (start, end, limit, offset),
    )
    return [
        RefillHistoryRow(
            id=int(r["id"]),
            food_id=int(r["food_id"]),
            food_name=r["food_name"],
            record_type=r["record_type"],
            amount_g=_dec(r["amount_g"]),
            weight_before_g=(
                Decimal(r["weight_before_g"]) if r["weight_before_g"] is not None else None
            ),
            baseline_weight_g=_dec(r["baseline_weight_g"]),
            note=r["note"],
            recorded_by=r["login_id"],
            recorded_at=r["recorded_at"],
        )
        for r in rows
    ]


def list_waste(
    connection: Any, start: datetime, end: datetime, limit: int, offset: int
) -> list[WasteHistoryRow]:
    """Food-loss records of every dish, newest first (``limit`` and ``offset`` are bound)."""
    rows = _fetch(
        connection,
        "SELECT w.id, w.food_id, f.name AS food_name, w.leftover_weight_g, "
        "w.discarded_weight_g, w.reason, w.note, w.recorded_at, u.login_id "
        "FROM waste_records w "
        "JOIN foods f ON f.id = w.food_id JOIN users u ON u.id = w.recorded_by "
        "WHERE w.recorded_at >= %s AND w.recorded_at < %s "
        "ORDER BY w.recorded_at DESC, w.id DESC LIMIT %s OFFSET %s",
        (start, end, limit, offset),
    )
    return [
        WasteHistoryRow(
            id=int(r["id"]),
            food_id=int(r["food_id"]),
            food_name=r["food_name"],
            leftover_g=_dec(r["leftover_weight_g"]),
            discarded_g=_dec(r["discarded_weight_g"]),
            reason=r["reason"],
            note=r["note"],
            recorded_by=r["login_id"],
            recorded_at=r["recorded_at"],
        )
        for r in rows
    ]
