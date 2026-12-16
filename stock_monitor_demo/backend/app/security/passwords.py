"""Password hashing (Argon2id) and the password policy.

Argon2id is the current recommended password hash. ``PasswordHasher()`` uses
the library's maintained default parameters, and every hash carries its own
random salt and parameters, so ``needs_rehash`` can upgrade old hashes
automatically after a future parameter change.
"""

from __future__ import annotations

from functools import lru_cache

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

MIN_LENGTH = 10
MAX_LENGTH = 128

_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    """Return an Argon2id hash string (includes salt and parameters)."""
    return _hasher.hash(password)


def verify_password(stored_hash: str, password: str) -> bool:
    """True only when ``password`` matches ``stored_hash``. Never raises for bad input."""
    try:
        return _hasher.verify(stored_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(stored_hash: str) -> bool:
    """True when the stored hash uses weaker parameters than the current defaults."""
    try:
        return _hasher.check_needs_rehash(stored_hash)
    except InvalidHashError:
        return False


@lru_cache(maxsize=1)
def _dummy_hash() -> str:
    return _hasher.hash("dummy-password-used-only-to-equalize-timing")


def burn_verification_time(password: str) -> None:
    """Spend the same time as a real verification.

    Used when the ID is unknown, locked or inactive, so the response time does
    not reveal whether an account exists.
    """
    verify_password(_dummy_hash(), password)


def validate_new_password(password: object, login_id: str = "") -> str | None:
    """Return a message describing why a NEW password is unacceptable, or None."""
    if not isinstance(password, str):
        return "Password must be text."
    try:
        password.encode("utf-8")
    except UnicodeEncodeError:
        return "Password contains characters that are not allowed."
    if not MIN_LENGTH <= len(password) <= MAX_LENGTH:
        return f"Password must be between {MIN_LENGTH} and {MAX_LENGTH} characters."
    if login_id and login_id.lower() in password.lower():
        return "Password must not contain the login ID."
    if len(set(password)) < 4:
        return "Password is too repetitive."
    return None
