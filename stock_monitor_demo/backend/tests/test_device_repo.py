"""Device, food and weight SQL: every statement parameterized, replay guard in one UPDATE."""

from __future__ import annotations

import inspect
import re
from datetime import datetime
from decimal import Decimal

import pymysql
import pytest
from test_user_repo import PAYLOAD, RecordingConnection, assert_parameterized

from app.repositories import device_repo, food_repo, weight_repo

NOW = datetime(2026, 11, 29, 12, 0, 0)
DEVICE_ROW = {
    "id": 3,
    "device_code": "tray-pi-01",
    "token_hash": "h" * 64,
    "tray_tare_g": "500.00",
    "max_weight_g": "20000.00",
    "food_id": None,
    "is_active": 1,
    "last_sequence": 41,
}


def test_get_by_code_is_parameterized_and_typed():
    connection = RecordingConnection(row=DEVICE_ROW)
    device = device_repo.get_by_code(connection, PAYLOAD)
    assert connection.cursor_obj.executed[0][1] == (PAYLOAD,)
    assert_parameterized(connection)
    assert device.max_weight_g == Decimal("20000.00")
    assert device.food_id is None and device.is_active is True


def test_get_by_code_returns_none_for_no_row():
    assert device_repo.get_by_code(RecordingConnection(row=None), "ghost") is None


def test_claim_sequence_is_a_single_conditional_update():
    connection = RecordingConnection()
    connection.cursor_obj.rowcount = 1
    assert device_repo.claim_sequence(connection, 3, 42, NOW) is True
    sql, params = connection.cursor_obj.executed[0]
    assert len(connection.cursor_obj.executed) == 1
    assert "last_sequence < %s" in sql and "is_active = 1" in sql
    assert params == (42, NOW, 3, 42)
    assert_parameterized(connection)


def test_claim_sequence_returns_false_when_nothing_matched():
    connection = RecordingConnection()
    connection.cursor_obj.rowcount = 0
    assert device_repo.claim_sequence(connection, 3, 42, NOW) is False


def test_create_device_is_parameterized():
    connection = RecordingConnection()
    assert device_repo.create_device(connection, PAYLOAD, PAYLOAD, Decimal("20000"), Decimal("500")) == 42
    assert_parameterized(connection)


def test_duplicate_device_is_translated():
    connection = RecordingConnection(error=pymysql.err.IntegrityError(1062, "Duplicate entry"))
    with pytest.raises(device_repo.DuplicateDeviceError):
        device_repo.create_device(connection, "x", "y", Decimal(1), Decimal(0))


def test_replace_token_is_parameterized_and_resets_the_sequence():
    connection = RecordingConnection()
    connection.cursor_obj.rowcount = 1
    assert device_repo.replace_token(connection, PAYLOAD, PAYLOAD) is True
    sql, _ = connection.cursor_obj.executed[0]
    assert "last_sequence = 0" in sql
    assert_parameterized(connection)


def test_food_lookup_excludes_deleted_dishes_and_is_parameterized():
    connection = RecordingConnection(row={"id": 1, "name": "Rice", "current_baseline_g": "4000.00"})
    food = food_repo.get_active_by_id(connection, 1)
    sql, params = connection.cursor_obj.executed[0]
    assert "deleted_at IS NULL" in sql and params == (1,)
    assert food.current_baseline_g == Decimal("4000.00")


def test_weight_insert_is_parameterized_and_append_only():
    connection = RecordingConnection()
    record_id = weight_repo.insert_weight_record(
        connection,
        device_id=3,
        food_id=None,
        sequence_number=1,
        gross_weight_g=Decimal("1"),
        net_weight_g=None,
        remaining_percent=None,
        is_heartbeat=True,
        measured_at=NOW,
        received_at=NOW,
    )
    sql, params = connection.cursor_obj.executed[0]
    assert record_id == 42 and sql.startswith("INSERT INTO weight_records")
    assert params[6] == 1  # heartbeat stored as 1
    assert_parameterized(connection)


def test_weight_duplicate_key_is_translated():
    connection = RecordingConnection(error=pymysql.err.IntegrityError(1062, "Duplicate entry"))
    with pytest.raises(weight_repo.DuplicateSequenceError):
        weight_repo.insert_weight_record(
            connection,
            device_id=3,
            food_id=None,
            sequence_number=1,
            gross_weight_g=Decimal("1"),
            net_weight_g=None,
            remaining_percent=None,
            is_heartbeat=False,
            measured_at=NOW,
            received_at=NOW,
        )


def test_weight_records_are_never_updated_or_deleted_by_code():
    source = inspect.getsource(weight_repo)
    assert re.search(r"\b(UPDATE|DELETE)\b", source) is None
