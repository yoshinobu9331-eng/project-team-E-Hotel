"""Creating staff accounts (used by the admin script now, the manager UI later)."""

from __future__ import annotations

from app.constants import ROLES
from app.exceptions import ApiError
from app.repositories import db, user_repo
from app.schemas.auth_schema import LOGIN_ID_PATTERN
from app.schemas.common import validation_error
from app.security import passwords
from app.services import audit_service


def create_user(
    login_id: str,
    password: str,
    role: str,
    *,
    created_by_user_id: int | None,
    client_ip: str | None,
) -> int:
    """Validate, hash the password with Argon2id, and store a new account.

    Returns:
        The new user's ID.

    Raises:
        ApiError: 400 for invalid input, 409 when the login ID is taken.
        DatabaseUnavailableError: the database could not be used.
    """
    errors: dict[str, str] = {}

    clean_login_id = login_id.strip() if isinstance(login_id, str) else ""
    if not LOGIN_ID_PATTERN.fullmatch(clean_login_id):
        errors["login_id"] = (
            "Use 3 to 50 letters, digits, dots, underscores or hyphens."
        )
    if role not in ROLES:
        errors["role"] = "Role must be chef or manager."
    password_problem = passwords.validate_new_password(password, clean_login_id)
    if password_problem:
        errors["password"] = password_problem
    if errors:
        raise validation_error(errors)

    password_hash = passwords.hash_password(password)
    try:
        with db.transaction() as connection:
            user_id = user_repo.create_user(
                connection, clean_login_id, password_hash, role
            )
            audit_service.record(
                connection,
                "user_created",
                user_id=created_by_user_id,
                entity_type="user",
                entity_id=user_id,
                details={"role": role},
                ip_address=client_ip,
            )
    except user_repo.DuplicateLoginIdError:
        raise ApiError(409, "login_id_taken", "That ID is already in use.") from None
    return user_id
