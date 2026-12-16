"""The Phase 7 SQL itself: every statement must be parameterized.

There is no MySQL in the test environment, so these tests record exactly what
would be sent to the database. They prove client-controlled values travel only
as parameters. They do NOT prove the SQL is valid MySQL; run it against a real
database to check that.
"""

from __future__ import annotations

import inspect
import re
from datetime import datetime
from decimal import Decimal

import pymysql
import pytest

from app.repositories import (
    customer_repo,
    device_repo,
    food_repo,
    preparation_repo,
    reservation_repo,
    weight_repo,
)

PAYLOAD = "x'; DROP TABLE foods; --"
NOW = datetime(2026, 12, 1, 9, 0, 0)


class RecordingCursor:
    def __init__(self, rows=None, error=None, rowcount=1):
        self.executed = []
        self._rows = list(rows or [])
        self._error = error
        self.lastrowid = 42
        self.rowcount = rowcount

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def execute(self, sql, params=None):
        self.executed.append((sql, params))
        if self._error:
            raise self._error

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return self._rows


class RecordingConnection:
    def __init__(self, **kwargs):
        self.cursor_obj = RecordingCursor(**kwargs)

    def cursor(self):
        return self.cursor_obj

    @property
    def last(self):
        return self.cursor_obj.executed[-1]


def assert_parameterized(connection):
    assert connection.cursor_obj.executed, "no SQL was executed"
    for sql, params in connection.cursor_obj.executed:
        assert PAYLOAD not in sql
        assert sql.count("%s") == len(params or ())


FOOD_VIEW_ROW = {
    "id": 3,
    "name": "Fried rice",
    "current_baseline_g": Decimal("4000.00"),
    "low_threshold_percent": Decimal("50.00"),
    "refill_threshold_percent": Decimal("30.00"),
    "device_code": "tray-pi-01",
    "tray_tare_g": Decimal("500.00"),
    "max_weight_g": Decimal("20000.00"),
    "last_seen_at": NOW,
    "net_weight_g": Decimal("2000.00"),
    "measured_at": NOW,
    "received_at": NOW,
}


# ---- foods --------------------------------------------------------------------------
def test_list_views_hides_deleted_dishes_and_orders_by_name():
    connection = RecordingConnection(rows=[FOOD_VIEW_ROW])
    views = food_repo.list_active_views(connection)
    sql, _ = connection.last
    assert "f.deleted_at IS NULL" in sql and "ORDER BY f.name" in sql
    assert views[0].latest_net_weight_g == Decimal("2000.00")
    assert views[0].device_code == "tray-pi-01"


def test_get_view_filters_by_a_bound_id():
    connection = RecordingConnection(rows=[FOOD_VIEW_ROW])
    assert food_repo.get_active_view(connection, 3).id == 3
    sql, params = connection.last
    assert params == (3,) and "f.id = %s" in sql and "f.deleted_at IS NULL" in sql
    assert_parameterized(connection)


def test_view_without_device_or_reading_has_none_fields():
    row = dict(FOOD_VIEW_ROW, device_code=None, tray_tare_g=None, max_weight_g=None,
               last_seen_at=None, net_weight_g=None, measured_at=None, received_at=None)
    view = food_repo.get_active_view(RecordingConnection(rows=[row]), 3)
    assert view.device_code is None and view.latest_net_weight_g is None


def test_get_view_returns_none_when_missing():
    assert food_repo.get_active_view(RecordingConnection(), 9) is None


def test_for_update_locks_the_row_and_skips_deleted_dishes():
    connection = RecordingConnection(rows=[{"id": 3, "name": "A", "current_baseline_g": Decimal("1")}])
    food_repo.get_active_for_update(connection, 3)
    sql, params = connection.last
    assert "FOR UPDATE" in sql and "deleted_at IS NULL" in sql and params == (3,)


def test_insert_food_is_parameterized():
    connection = RecordingConnection()
    food_id = food_repo.insert_food(
        connection, name=PAYLOAD, baseline_g=Decimal("100"), low_threshold_percent=Decimal("50"),
        refill_threshold_percent=Decimal("30"), created_by=1,
    )
    assert food_id == 42
    assert connection.last[1][0] == PAYLOAD
    assert_parameterized(connection)


def test_duplicate_food_name_is_translated():
    error = pymysql.err.IntegrityError(1062, "Duplicate entry for key 'uq_foods_active_name'")
    with pytest.raises(food_repo.DuplicateFoodNameError):
        food_repo.insert_food(
            RecordingConnection(error=error), name="A", baseline_g=Decimal("1"),
            low_threshold_percent=Decimal("50"), refill_threshold_percent=Decimal("30"), created_by=1,
        )


def test_other_integrity_errors_are_not_hidden():
    error = pymysql.err.IntegrityError(1452, "Cannot add or update a child row")
    with pytest.raises(pymysql.err.IntegrityError):
        food_repo.insert_food(
            RecordingConnection(error=error), name="A", baseline_g=Decimal("1"),
            low_threshold_percent=Decimal("50"), refill_threshold_percent=Decimal("30"), created_by=1,
        )


def test_soft_delete_updates_instead_of_deleting():
    connection = RecordingConnection()
    food_repo.soft_delete(connection, 3, 7, NOW)
    sql, params = connection.last
    assert sql.startswith("UPDATE foods SET deleted_at") and params == (NOW, 7, 3)
    assert_parameterized(connection)


def test_update_baseline_is_parameterized():
    connection = RecordingConnection()
    food_repo.update_baseline(connection, 3, Decimal("2000.00"))
    assert connection.last[1] == (Decimal("2000.00"), 3)
    assert_parameterized(connection)


# ---- preparation records ----------------------------------------------------------------
def test_insert_preparation_record_is_parameterized():
    connection = RecordingConnection()
    record_id = preparation_repo.insert_record(
        connection, food_id=3, record_type="refill", amount_g=Decimal("1500"),
        weight_before_g=None, baseline_weight_g=Decimal("2000"), note=PAYLOAD,
        recorded_by=7, recorded_at=NOW,
    )
    assert record_id == 42
    sql, params = connection.last
    assert sql.startswith("INSERT INTO preparation_records") and PAYLOAD in params
    assert_parameterized(connection)


def test_last_recorded_at_reads_the_maximum():
    connection = RecordingConnection(rows=[{"last_at": NOW}])
    assert preparation_repo.get_last_recorded_at(connection, 3) == NOW
    assert connection.last[1] == (3,)
    assert preparation_repo.get_last_recorded_at(RecordingConnection(rows=[{"last_at": None}]), 3) is None


def test_history_query_sends_paging_as_parameters_and_joins_the_user():
    row = {"id": 1, "record_type": "refill", "amount_g": Decimal("5"), "weight_before_g": None,
           "baseline_weight_g": Decimal("9"), "note": None, "recorded_at": NOW, "login_id": "chef01"}
    connection = RecordingConnection(rows=[row])
    result = preparation_repo.list_for_food(connection, 3, 51, 100)
    sql, params = connection.last
    assert params == (3, 51, 100) and "LIMIT %s OFFSET %s" in sql and "JOIN users" in sql
    assert result[0].recorded_by == "chef01"
    assert_parameterized(connection)


# ---- weight lookups ------------------------------------------------------------------------
def test_latest_reading_lookup():
    connection = RecordingConnection(rows=[{"net_weight_g": Decimal("1234.50"), "received_at": NOW}])
    reading = weight_repo.get_latest_for_food(connection, 3)
    assert reading.net_weight_g == Decimal("1234.50") and reading.received_at == NOW
    assert connection.last[1] == (3,) and "net_weight_g IS NOT NULL" in connection.last[0]
    assert weight_repo.get_latest_for_food(RecordingConnection(), 3) is None


def test_lowest_reading_lookup():
    connection = RecordingConnection(rows=[{"lowest": Decimal("900.00")}])
    assert weight_repo.get_min_net_since(connection, 3, NOW) == Decimal("900.00")
    assert connection.last[1] == (3, NOW)
    assert weight_repo.get_min_net_since(RecordingConnection(rows=[{"lowest": None}]), 3, NOW) is None


# ---- devices -------------------------------------------------------------------------------
def test_assign_food_is_one_conditional_update():
    connection = RecordingConnection(rowcount=1)
    assert device_repo.assign_food(connection, 5, 3) is True
    sql, params = connection.last
    assert params == (3, 5) and "food_id IS NULL" in sql and "is_active = 1" in sql


def test_assign_food_reports_a_taken_tray():
    assert device_repo.assign_food(RecordingConnection(rowcount=0), 5, 3) is False


def test_clear_food_and_lookup_are_parameterized():
    connection = RecordingConnection()
    device_repo.clear_food(connection, 3)
    assert connection.last[1] == (3,)
    row = {"id": 5, "device_code": "tray-pi-01", "token_hash": "h" * 64, "tray_tare_g": Decimal("500"),
           "max_weight_g": Decimal("20000"), "food_id": 3, "is_active": 1, "last_sequence": 4}
    found = device_repo.get_active_by_food_id(RecordingConnection(rows=[row]), 3)
    assert found.device_code == "tray-pi-01" and found.food_id == 3


# ---- headcount -----------------------------------------------------------------------------
def test_counts_are_locked_for_update():
    row = {"current_count": 3, "expected_count": 4, "updated_at": NOW}
    connection = RecordingConnection(rows=[row])
    counts = customer_repo.get_counts_for_update(connection)
    assert "FOR UPDATE" in connection.last[0]
    assert (counts.current_count, counts.expected_count) == (3, 4)
    plain = RecordingConnection(rows=[row])
    customer_repo.get_counts(plain)
    assert "FOR UPDATE" not in plain.last[0]


def test_set_counts_and_event_are_parameterized():
    connection = RecordingConnection()
    customer_repo.set_counts(connection, 5, 6)
    assert connection.last[1] == (5, 6)
    customer_repo.insert_event(
        connection, event_type="walk_in_arrival", party_size=2, reservation_id=None,
        current_after=5, expected_after=6, created_by=1, created_at=NOW,
    )
    sql, params = connection.last
    assert sql.startswith("INSERT INTO customer_events") and params[0] == "walk_in_arrival"
    assert_parameterized(connection)


def test_reservation_statements_are_parameterized():
    connection = RecordingConnection()
    assert reservation_repo.create(
        connection, party_size=4, reference_label=PAYLOAD, reservation_time=None, created_by=1
    ) == 42
    assert connection.last[1][1] == PAYLOAD
    reservation_repo.set_status(connection, 9, "cancelled")
    assert connection.last[1] == ("cancelled", 9)
    row = {"id": 9, "party_size": 4, "reference_label": None, "reservation_time": None, "status": "confirmed"}
    locked = RecordingConnection(rows=[row])
    assert reservation_repo.get_for_update(locked, 9).status == "confirmed"
    assert "FOR UPDATE" in locked.last[0] and locked.last[1] == (9,)
    listing = RecordingConnection(rows=[row])
    reservation_repo.list_confirmed(listing, 200)
    assert listing.last[1] == (200,) and "status = 'confirmed'" in listing.last[0]
    assert_parameterized(connection)


# ---- general rules --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "module",
    [food_repo, preparation_repo, customer_repo, reservation_repo, weight_repo, device_repo],
)
def test_no_repository_deletes_rows(module):
    assert re.search(r"\bDELETE\s+FROM\b", inspect.getsource(module), re.IGNORECASE) is None


@pytest.mark.parametrize(
    "module",
    [food_repo, preparation_repo, customer_repo, reservation_repo, weight_repo, device_repo],
)
def test_sql_is_never_built_with_formatting(module):
    source = inspect.getsource(module)
    assert not re.search(r'execute\(\s*f["\']', source)
    assert not re.search(r'execute\([^)]*(%\s*\(|\.format\()', source)


def test_update_details_is_parameterized():
    connection = RecordingConnection()
    food_repo.update_details(
        connection, 3, name=PAYLOAD, low_threshold_percent=Decimal("50"),
        refill_threshold_percent=Decimal("30"),
    )
    sql, params = connection.last
    assert sql.startswith("UPDATE foods SET name") and "deleted_at IS NULL" in sql
    assert params == (PAYLOAD, Decimal("50"), Decimal("30"), 3)
    assert_parameterized(connection)


def test_get_thresholds_is_parameterized():
    connection = RecordingConnection(
        rows=[{"low_threshold_percent": Decimal("50"), "refill_threshold_percent": Decimal("30")}]
    )
    assert food_repo.get_thresholds(connection, 3) == (Decimal("50"), Decimal("30"))
    assert connection.last[1] == (3,)
    assert_parameterized(connection)
