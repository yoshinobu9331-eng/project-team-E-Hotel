"""MySQL connection pool and transaction helpers.

Why PyMySQL + DBUtils: PyMySQL is a pure-Python, actively maintained driver
(no compiler needed on any Python version). Flask has no built-in pool, and
DBUtils supplies a small, well-known thread-safe one.

Rules for code that uses this module:
* Pass values only as query parameters: ``cursor.execute(sql, (value,))``.
  Never build SQL with f-strings, ``%`` or ``+`` on external input.
* Use ``transaction()`` for anything that writes. It commits on success and
  rolls back on any error.
* Driver errors that mean "database unreachable or busy" become
  ``DatabaseUnavailableError`` (HTTP 503). ``IntegrityError`` and similar are
  NOT masked, so repositories can handle expected conflicts such as a
  duplicate sequence number.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pymysql
from dbutils.pooled_db import PooledDB, TooManyConnections
from flask import Flask, current_app
from pymysql.cursors import DictCursor

from app.exceptions import DatabaseUnavailableError

logger = logging.getLogger(__name__)

_POOL_KEY = "db_pool"


def init_db(app: Flask) -> None:
    """Create the connection pool. No connection is opened until first use."""
    config = app.config
    if not (config.get("DB_HOST") and config.get("DB_USER")):
        app.extensions[_POOL_KEY] = None
        app.logger.warning("Database is not configured; database features are unavailable.")
        return

    pool_size = config["DB_POOL_SIZE"]
    ssl_options = {"ca": config["DB_SSL_CA"]} if config.get("DB_SSL_CA") else None

    app.extensions[_POOL_KEY] = PooledDB(
        creator=pymysql,
        mincached=0,
        maxcached=pool_size,
        maxshared=0,
        maxconnections=pool_size,
        # Fail fast (HTTP 503) instead of letting requests pile up forever.
        blocking=False,
        reset=True,  # always roll back when a connection returns to the pool
        ping=1,  # check the connection is alive each time it is handed out
        host=config["DB_HOST"],
        port=config["DB_PORT"],
        user=config["DB_USER"],
        password=config["DB_PASSWORD"] or "",
        database=config["DB_NAME"],
        charset="utf8mb4",
        cursorclass=DictCursor,
        autocommit=False,
        connect_timeout=config["DB_CONNECT_TIMEOUT"],
        read_timeout=config["DB_READ_TIMEOUT"],
        write_timeout=config["DB_WRITE_TIMEOUT"],
        ssl=ssl_options,
        # The schema stores every DATETIME in UTC.
        init_command="SET time_zone = '+00:00'",
    )


def _close_quietly(connection: Any) -> None:
    try:
        connection.close()
    except Exception:  # noqa: BLE001 - closing must never mask the real error
        logger.warning("Failed to return a database connection to the pool", exc_info=True)


def _rollback_quietly(connection: Any) -> None:
    try:
        connection.rollback()
    except Exception:  # noqa: BLE001 - the original error is more important
        logger.warning("Rollback failed", exc_info=True)


@contextmanager
def get_connection() -> Iterator[Any]:
    """Borrow a pooled connection and always return it.

    Raises:
        DatabaseUnavailableError: no pool is configured, the pool is exhausted,
            or the database cannot be reached.
    """
    pool = current_app.extensions.get(_POOL_KEY)
    if pool is None:
        raise DatabaseUnavailableError("Database is not configured.")
    try:
        connection = pool.connection()
    except (pymysql.MySQLError, TooManyConnections) as exc:
        raise DatabaseUnavailableError("Could not obtain a database connection.") from exc
    try:
        yield connection
    except (pymysql.err.OperationalError, pymysql.err.InterfaceError) as exc:
        raise DatabaseUnavailableError("Database operation failed.") from exc
    finally:
        _close_quietly(connection)


@contextmanager
def transaction() -> Iterator[Any]:
    """Run a block as one transaction: commit on success, roll back on error."""
    with get_connection() as connection:
        try:
            yield connection
            connection.commit()
        except BaseException:
            _rollback_quietly(connection)
            raise


def check_database() -> None:
    """Run ``SELECT 1``. Raises ``DatabaseUnavailableError`` on failure."""
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
