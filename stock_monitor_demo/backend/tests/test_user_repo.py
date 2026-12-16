"""The SQL itself: every statement must be parameterized.

There is no MySQL in the test environment, so these tests record exactly what
would be sent to the database. They prove that client-controlled values travel
only as parameters. They do NOT prove the SQL is valid MySQL; that has to be
checked against a real database.
"""

from __future__ import annotations

from datetime import datetime

import pymysql
import pytest

from app.repositories import audit_repo, user_repo

PAYLOAD = "x'; DROP TABLE users; --"
NOW = datetime(2026, 11, 29, 12, 0, 0)


class RecordingCursor:
    def __init__(self, row=None, error=None):
        self.executed = []
        self._row = row
        self._error = error
        self.lastrowid = 42

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def execute(self, sql, params=None):
        self.executed.append((sql, params))
        if self._error:
            raise self._error

    def fetchone(self):
        return self._row


class RecordingConnection:
    def __init__(self, **kwargs):
        self.cursor_obj = RecordingCursor(**kwargs)

    def cursor(self):
        return self.cursor_obj


def assert_parameterized(connection):
    assert connection.cursor_obj.executed, "no SQL was executed"
    for sql, params in connection.cursor_obj.executed:
        assert PAYLOAD not in sql
        assert sql.count("%s") == len(params)


USER_ROW = {
    "id": 7,
    "login_id": "chef01",
    "password_hash": "$argon2id$stored",
    "role": "chef",
    "is_active": 1,
    "failed_login_count": 2,
    "locked_until": None,
}


def test_lookup_by_login_id_uses_a_bound_parameter_and_locks_the_row():
    connection = RecordingConnection(row=USER_ROW)
    user = user_repo.get_by_login_id_for_update(connection, PAYLOAD)
    sql, params = connection.cursor_obj.executed[0]
    assert params == (PAYLOAD,)
    assert "FOR UPDATE" in sql
    assert_parameterized(connection)
    assert user.id == 7 and user.is_active is True


def test_lookup_returns_none_when_no_row():
    assert user_repo.get_by_login_id_for_update(RecordingConnection(row=None), "nobody") is None


def test_lookup_by_id_is_parameterized():
    connection = RecordingConnection(row=USER_ROW)
    user_repo.get_by_id(connection, 7)
    assert connection.cursor_obj.executed[0][1] == (7,)
    assert_parameterized(connection)


def test_record_login_success_is_parameterized():
    connection = RecordingConnection()
    user_repo.record_login_success(connection, 7, NOW, PAYLOAD)
    assert connection.cursor_obj.executed[0][1] == (NOW, PAYLOAD, 7)
    assert_parameterized(connection)


def test_record_login_failure_is_parameterized():
    connection = RecordingConnection()
    user_repo.record_login_failure(connection, 7, 3, NOW)
    assert connection.cursor_obj.executed[0][1] == (3, NOW, 7)
    assert_parameterized(connection)


def test_create_user_is_parameterized_and_returns_the_new_id():
    connection = RecordingConnection()
    assert user_repo.create_user(connection, PAYLOAD, PAYLOAD, "manager") == 42
    assert connection.cursor_obj.executed[0][1] == (PAYLOAD, PAYLOAD, "manager")
    assert_parameterized(connection)


def test_duplicate_login_id_is_translated():
    connection = RecordingConnection(
        error=pymysql.err.IntegrityError(1062, "Duplicate entry 'x' for key 'uq_users_login_id'")
    )
    with pytest.raises(user_repo.DuplicateLoginIdError):
        user_repo.create_user(connection, "chef01", "hash", "chef")


def test_other_integrity_errors_are_not_hidden():
    connection = RecordingConnection(
        error=pymysql.err.IntegrityError(1452, "Cannot add or update a child row")
    )
    with pytest.raises(pymysql.err.IntegrityError):
        user_repo.create_user(connection, "chef01", "hash", "chef")


def test_audit_insert_is_parameterized_and_append_only():
    connection = RecordingConnection()
    audit_repo.insert_audit_log(
        connection,
        user_id=None,
        action=PAYLOAD,
        entity_type=PAYLOAD,
        entity_id=None,
        details_json=PAYLOAD,
        ip_address=PAYLOAD,
    )
    sql, _ = connection.cursor_obj.executed[0]
    assert sql.startswith("INSERT INTO audit_logs")
    assert_parameterized(connection)


def test_no_repository_statement_deletes_rows():
    import inspect
    import re

    for module in (user_repo, audit_repo):
        source = inspect.getsource(module)
        assert re.search(r"\bDELETE\s+FROM\b", source, re.IGNORECASE) is None
