"""Database helpers, using fake connections (no real MySQL needed)."""

from __future__ import annotations

import pymysql
import pytest
from dbutils.pooled_db import TooManyConnections

from app.exceptions import DatabaseUnavailableError
from app.repositories.db import check_database, get_connection, transaction


class FakeConnection:
    def __init__(self, commit_error: Exception | None = None) -> None:
        self.commit_error = commit_error
        self.committed = False
        self.rolled_back = False
        self.closed = False

    def commit(self) -> None:
        if self.commit_error:
            raise self.commit_error
        self.committed = True

    def rollback(self) -> None:
        self.rolled_back = True

    def close(self) -> None:
        self.closed = True


class FakePool:
    def __init__(self, connection=None, error: Exception | None = None) -> None:
        self._connection = connection
        self._error = error

    def connection(self):
        if self._error:
            raise self._error
        return self._connection


def test_transaction_commits_on_success(app):
    connection = FakeConnection()
    app.extensions["db_pool"] = FakePool(connection)
    with app.app_context():
        with transaction() as active:
            assert active is connection
    assert connection.committed
    assert not connection.rolled_back
    assert connection.closed


def test_transaction_rolls_back_and_reraises_on_error(app):
    connection = FakeConnection()
    app.extensions["db_pool"] = FakePool(connection)
    with app.app_context():
        with pytest.raises(ValueError):
            with transaction():
                raise ValueError("boom")
    assert connection.rolled_back
    assert not connection.committed
    assert connection.closed


def test_lost_connection_becomes_database_unavailable(app):
    connection = FakeConnection()
    app.extensions["db_pool"] = FakePool(connection)
    with app.app_context():
        with pytest.raises(DatabaseUnavailableError):
            with transaction():
                raise pymysql.err.OperationalError(2013, "Lost connection to server")
    assert connection.rolled_back
    assert connection.closed


def test_commit_failure_becomes_database_unavailable(app):
    connection = FakeConnection(
        commit_error=pymysql.err.OperationalError(2006, "Server has gone away")
    )
    app.extensions["db_pool"] = FakePool(connection)
    with app.app_context():
        with pytest.raises(DatabaseUnavailableError):
            with transaction():
                pass
    assert connection.rolled_back
    assert connection.closed


def test_integrity_error_is_not_masked(app):
    connection = FakeConnection()
    app.extensions["db_pool"] = FakePool(connection)
    with app.app_context():
        with pytest.raises(pymysql.err.IntegrityError):
            with transaction():
                raise pymysql.err.IntegrityError(1062, "Duplicate entry")
    assert connection.rolled_back


def test_pool_connect_failure_becomes_database_unavailable(app):
    app.extensions["db_pool"] = FakePool(
        error=pymysql.err.OperationalError(2003, "Can't connect to MySQL server")
    )
    with app.app_context():
        with pytest.raises(DatabaseUnavailableError):
            with get_connection():
                pass


def test_exhausted_pool_becomes_database_unavailable(app):
    app.extensions["db_pool"] = FakePool(error=TooManyConnections())
    with app.app_context():
        with pytest.raises(DatabaseUnavailableError):
            with get_connection():
                pass


def test_missing_database_configuration_becomes_database_unavailable(app):
    assert app.extensions["db_pool"] is None
    with app.app_context():
        with pytest.raises(DatabaseUnavailableError):
            check_database()
