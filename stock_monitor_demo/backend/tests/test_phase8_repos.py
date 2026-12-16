"""The Phase 8 SQL: parameterized, read-only for reports, and escaped for the driver.

As in Phase 7 there is no MySQL here, so these tests record what would be sent.
They prove that client-controlled values travel only as parameters and that the
statements survive the driver's ``%`` formatting. They do NOT prove the SQL
runs on MySQL 8: run the reports once against the real database.
"""

from __future__ import annotations

import inspect
import re
from datetime import datetime
from decimal import Decimal

import pytest
from test_phase7_repos import PAYLOAD, RecordingConnection, assert_parameterized

from app.repositories import report_repo, waste_repo

START = datetime(2026, 11, 1, 15, 0)
END = datetime(2026, 11, 8, 15, 0)
NOW = datetime(2026, 11, 29, 12, 0)

QUERIES = [
    ("list_foods", ()),
    ("consumption_by_bucket", (START, END, Decimal("2"))),
    ("preparation_by_bucket", (START, END)),
    ("preparation_by_food", (START, END)),
    ("waste_by_bucket", (START, END)),
    ("waste_by_food", (START, END)),
    ("customers_by_bucket", (START, END)),
    ("run_out_cycles", (START, END)),
    ("list_preparations", (START, END, 51, 100)),
    ("list_waste", (START, END, 51, 100)),
]


def run(name, args):
    connection = RecordingConnection()
    getattr(report_repo, name)(connection, *args)
    return connection


@pytest.mark.parametrize(("name", "args"), QUERIES)
def test_values_are_sent_as_parameters_in_order(name, args):
    connection = run(name, args)
    sql, params = connection.last
    assert tuple(params) == tuple(args)
    assert_parameterized(connection)


@pytest.mark.parametrize(("name", "args"), QUERIES)
def test_statement_survives_driver_percent_formatting(name, args):
    """PyMySQL does ``sql % params``: a stray single ``%`` would crash it at run time."""
    sql, params = run(name, args).last
    formatted = sql % tuple("'?'" for _ in params)
    assert "%s" not in formatted


@pytest.mark.parametrize(("name", "args"), QUERIES)
def test_reports_only_read(name, args):
    sql, _ = run(name, args).last
    assert sql.lstrip().upper().startswith("SELECT")
    assert not re.search(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|CREATE|GRANT)\b", sql, re.IGNORECASE)


@pytest.mark.parametrize("name", [n for n, _ in QUERIES])
def test_the_period_is_half_open(name):
    sql, _ = run(name, dict(QUERIES)[name]).last
    if name != "list_foods":
        assert ">= %s" in sql and "< %s" in sql and "<= %s" not in sql


def test_history_pages_are_bound_and_stable():
    for name in ("list_preparations", "list_waste"):
        sql, params = run(name, dict(QUERIES)[name]).last
        assert sql.endswith("LIMIT %s OFFSET %s") and params[-2:] == (51, 100)
        assert "ORDER BY" in sql and ".id DESC" in sql  # a total order, so pages never repeat rows
        assert "JOIN users" in sql and "JOIN foods" in sql


def test_consumption_counts_only_drops_over_the_noise_limit():
    sql, params = run("consumption_by_bucket", dict(QUERIES)["consumption_by_bucket"]).last
    assert "LAG(w.net_weight_g) OVER (PARTITION BY w.food_id ORDER BY w.measured_at, w.id)" in sql
    assert "- w.net_weight_g AS drop_g" in sql  # earlier minus later: a positive number is food removed
    assert "d.drop_g >= %s" in sql
    assert "w.net_weight_g IS NOT NULL" in sql and "w.food_id IS NOT NULL" in sql
    assert params[2] == Decimal("2")


def test_buckets_are_30_minutes_in_utc():
    sql, _ = run("preparation_by_bucket", (START, END)).last
    assert "MOD(MINUTE(recorded_at), 30)" in sql
    assert "'%%Y-%%m-%%d %%H:%%i:00'" in sql


def test_customer_arrivals_are_walk_ins_and_check_ins_only():
    sql, _ = run("customers_by_bucket", (START, END)).last
    assert "event_type IN ('walk_in_arrival', 'reservation_check_in')" in sql
    assert "MAX(current_after)" in sql


def test_cycles_use_the_dishes_own_refill_threshold_and_stop_at_the_next_preparation():
    sql, _ = run("run_out_cycles", (START, END)).last
    assert "w.remaining_percent <= f.refill_threshold_percent" in sql
    assert "c.next_at IS NULL OR w.measured_at < c.next_at" in sql
    assert "w.measured_at > c.recorded_at" in sql


# ---- converting rows --------------------------------------------------------------------------------
def test_buckets_come_back_as_datetimes_from_strings_or_datetimes():
    assert report_repo.to_datetime("2026-11-02 03:30:00") == datetime(2026, 11, 2, 3, 30)
    assert report_repo.to_datetime(datetime(2026, 11, 2, 3, 30)) == datetime(2026, 11, 2, 3, 30)


def test_rows_are_converted_to_typed_values():
    connection = RecordingConnection(rows=[
        {"food_id": 1, "bucket": "2026-11-02 03:30:00", "grams": Decimal("12.50")}
    ])
    row = report_repo.consumption_by_bucket(connection, START, END, Decimal("2"))[0]
    assert (row.food_id, row.bucket, row.grams) == (1, datetime(2026, 11, 2, 3, 30), Decimal("12.50"))


def test_customer_rows_treat_missing_numbers_as_zero():
    connection = RecordingConnection(rows=[{"bucket": "2026-11-02 03:30:00", "arrivals": None, "peak_current": None}])
    row = report_repo.customers_by_bucket(connection, START, END)[0]
    assert (row.arrivals, row.peak_current) == (0, 0)


def test_food_names_flag_deleted_dishes():
    connection = RecordingConnection(rows=[
        {"id": 1, "name": "A", "deleted_at": None},
        {"id": 2, "name": "B", "deleted_at": NOW},
    ])
    assert [(f.id, f.deleted) for f in report_repo.list_foods(connection)] == [(1, False), (2, True)]


def test_cycle_rows():
    connection = RecordingConnection(rows=[{"food_id": 3, "started_at": START, "low_at": None}])
    cycle = report_repo.run_out_cycles(connection, START, END)[0]
    assert (cycle.food_id, cycle.started_at, cycle.low_at) == (3, START, None)


# ---- waste insert ---------------------------------------------------------------------------------------
def test_waste_insert_is_parameterized_and_treats_text_as_data():
    connection = RecordingConnection()
    record_id = waste_repo.insert_record(
        connection, food_id=3, leftover_weight_g=Decimal("800"), discarded_weight_g=Decimal("300"),
        reason="expired", note=PAYLOAD, recorded_by=7, recorded_at=NOW,
    )
    assert record_id == 42
    sql, params = connection.last
    assert sql.startswith("INSERT INTO waste_records") and PAYLOAD in params
    assert_parameterized(connection)


@pytest.mark.parametrize("module", [report_repo, waste_repo])
def test_no_delete_or_formatted_sql_in_the_new_repositories(module):
    source = inspect.getsource(module)
    assert re.search(r"\bDELETE\s+FROM\b", source, re.IGNORECASE) is None
    assert not re.search(r'execute\(\s*f["\']', source)
    assert not re.search(r"execute\([^)]*(%\s*\(|\.format\()", source)
