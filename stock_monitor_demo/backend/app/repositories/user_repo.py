"""SQL for the ``users`` table. Parameterized statements only."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

import pymysql

_DUPLICATE_ENTRY = 1062


class DuplicateLoginIdError(Exception):
    """A user with this login ID already exists."""


@dataclass(frozen=True)
class UserRecord:
    """A row of ``users``. ``password_hash`` must never leave the service layer."""

    id: int
    login_id: str
    password_hash: str
    role: str
    is_active: bool
    failed_login_count: int
    locked_until: datetime | None


def _to_record(row: dict[str, Any]) -> UserRecord:
    return UserRecord(
        id=int(row["id"]),
        login_id=row["login_id"],
        password_hash=row["password_hash"],
        role=row["role"],
        is_active=bool(row["is_active"]),
        failed_login_count=int(row["failed_login_count"]),
        locked_until=row["locked_until"],
    )


def get_by_login_id_for_update(connection: Any, login_id: str) -> UserRecord | None:
    """Fetch a user by login ID and lock the row until the transaction ends.

    The lock makes simultaneous login attempts for one account run one after
    the other, so the failed-attempt counter cannot be bypassed by racing.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT id, login_id, password_hash, role, is_active, "
            "failed_login_count, locked_until "
            "FROM users WHERE login_id = %s FOR UPDATE",
            (login_id,),
        )
        row = cursor.fetchone()
    return _to_record(row) if row else None


def get_by_id(connection: Any, user_id: int) -> UserRecord | None:
    """Fetch a user by primary key (used on every authenticated request)."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT id, login_id, password_hash, role, is_active, "
            "failed_login_count, locked_until "
            "FROM users WHERE id = %s",
            (user_id,),
        )
        row = cursor.fetchone()
    return _to_record(row) if row else None


def record_login_success(
    connection: Any,
    user_id: int,
    now: datetime,
    new_password_hash: str | None = None,
) -> None:
    """Reset the failure counter and lock; optionally store an upgraded hash."""
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE users SET failed_login_count = 0, locked_until = NULL, "
            "last_login_at = %s, password_hash = COALESCE(%s, password_hash) "
            "WHERE id = %s",
            (now, new_password_hash, user_id),
        )


def record_login_failure(
    connection: Any,
    user_id: int,
    failed_login_count: int,
    locked_until: datetime | None,
) -> None:
    """Store the new failure count and, if the account is now locked, until when."""
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE users SET failed_login_count = %s, locked_until = %s WHERE id = %s",
            (failed_login_count, locked_until, user_id),
        )


def create_user(
    connection: Any, login_id: str, password_hash: str, role: str
) -> int:
    """Insert a user and return its ID.

    Raises:
        DuplicateLoginIdError: the login ID is already taken.
    """
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO users (login_id, password_hash, role) VALUES (%s, %s, %s)",
                (login_id, password_hash, role),
            )
            return int(cursor.lastrowid)
    except pymysql.err.IntegrityError as exc:
        if exc.args and exc.args[0] == _DUPLICATE_ENTRY:
            raise DuplicateLoginIdError from exc
        raise
