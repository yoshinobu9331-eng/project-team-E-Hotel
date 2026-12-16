"""Login logic: password check, lockout, and audit trail.

Security properties
* One generic failure for every reason (unknown ID, wrong password, locked,
  inactive), so the response never reveals which IDs exist.
* A dummy password check runs on the failure paths that skip the real one,
  so response times do not reveal which IDs exist either.
* Failed attempts are counted per account. After ``max_failures`` the account
  is locked for ``lockout_minutes``, and the lock expires by itself.
* The user row is locked (SELECT ... FOR UPDATE) during the attempt, so
  parallel guesses cannot dodge the counter.
* Nothing typed into the login form is written to the audit log.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta

from app import timeutil
from app.repositories import db, user_repo
from app.security import passwords
from app.services import audit_service

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LoginPolicy:
    max_failures: int
    lockout_minutes: int


@dataclass(frozen=True)
class AuthenticatedUser:
    """The safe, public view of a user: no password hash, no counters."""

    id: int
    login_id: str
    role: str


def authenticate(
    login_id: str,
    password: str,
    *,
    policy: LoginPolicy,
    client_ip: str | None,
) -> AuthenticatedUser | None:
    """Check credentials. Returns the user on success and None on ANY failure.

    Raises:
        DatabaseUnavailableError: the database could not be used.
    """
    now = timeutil.utcnow()

    with db.transaction() as connection:
        user = user_repo.get_by_login_id_for_update(connection, login_id)

        if user is None:
            passwords.burn_verification_time(password)
            audit_service.record(
                connection,
                "login_failure",
                details={"reason": "unknown_id"},
                ip_address=client_ip,
            )
            logger.warning("Failed login (unknown ID) from %s", client_ip)
            return None

        if user.locked_until is not None and user.locked_until > now:
            passwords.burn_verification_time(password)
            audit_service.record(
                connection,
                "login_blocked",
                user_id=user.id,
                details={"reason": "account_locked"},
                ip_address=client_ip,
            )
            logger.warning("Login blocked (locked account, user %s) from %s", user.id, client_ip)
            return None

        if not user.is_active:
            passwords.burn_verification_time(password)
            audit_service.record(
                connection,
                "login_failure",
                user_id=user.id,
                details={"reason": "inactive_account"},
                ip_address=client_ip,
            )
            logger.warning("Failed login (inactive user %s) from %s", user.id, client_ip)
            return None

        if not passwords.verify_password(user.password_hash, password):
            # A lock that has already expired starts the counting again.
            previous_failures = 0 if user.locked_until is not None else user.failed_login_count
            failures = previous_failures + 1
            locked_until = (
                now + timedelta(minutes=policy.lockout_minutes)
                if failures >= policy.max_failures
                else None
            )
            user_repo.record_login_failure(connection, user.id, failures, locked_until)
            audit_service.record(
                connection,
                "login_failure",
                user_id=user.id,
                details={"reason": "bad_password", "failed_count": failures},
                ip_address=client_ip,
            )
            logger.warning(
                "Failed login (bad password, user %s, failure %s) from %s",
                user.id,
                failures,
                client_ip,
            )
            if locked_until is not None:
                audit_service.record(
                    connection,
                    "account_locked",
                    user_id=user.id,
                    details={"minutes": policy.lockout_minutes},
                    ip_address=client_ip,
                )
                logger.warning("Account locked: user %s", user.id)
            return None

        upgraded_hash = (
            passwords.hash_password(password)
            if passwords.needs_rehash(user.password_hash)
            else None
        )
        user_repo.record_login_success(connection, user.id, now, upgraded_hash)
        audit_service.record(
            connection, "login_success", user_id=user.id, ip_address=client_ip
        )
        return AuthenticatedUser(id=user.id, login_id=user.login_id, role=user.role)


def get_active_user(user_id: int) -> AuthenticatedUser | None:
    """Load a user for an already-logged-in session; None if gone or inactive."""
    with db.get_connection() as connection:
        user = user_repo.get_by_id(connection, user_id)
    if user is None or not user.is_active:
        return None
    return AuthenticatedUser(id=user.id, login_id=user.login_id, role=user.role)


def record_logout(user_id: int, client_ip: str | None) -> None:
    """Write the logout audit entry."""
    with db.transaction() as connection:
        audit_service.record(
            connection, "logout", user_id=user_id, ip_address=client_ip
        )
