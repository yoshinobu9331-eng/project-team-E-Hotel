"""Password hashing and password policy."""

from __future__ import annotations

import pytest

from app.security import passwords


def test_hash_is_argon2id_and_never_contains_the_password():
    stored = passwords.hash_password("correct-horse-battery-9")
    assert stored.startswith("$argon2id$")
    assert "correct-horse" not in stored


def test_same_password_gets_a_different_hash_each_time():
    first = passwords.hash_password("correct-horse-battery-9")
    second = passwords.hash_password("correct-horse-battery-9")
    assert first != second


def test_correct_password_verifies():
    stored = passwords.hash_password("correct-horse-battery-9")
    assert passwords.verify_password(stored, "correct-horse-battery-9") is True


def test_wrong_password_does_not_verify():
    stored = passwords.hash_password("correct-horse-battery-9")
    assert passwords.verify_password(stored, "correct-horse-battery-8") is False


@pytest.mark.parametrize("broken", ["", "plaintext", "$argon2id$garbage", "$2b$12$abc"])
def test_malformed_stored_hash_never_verifies_and_never_raises(broken):
    assert passwords.verify_password(broken, "anything-at-all-1") is False


def test_fresh_hash_does_not_need_rehash():
    assert passwords.needs_rehash(passwords.hash_password("correct-horse-battery-9")) is False


def test_burn_verification_time_never_raises():
    passwords.burn_verification_time("whatever")


@pytest.mark.parametrize(
    ("password", "login_id", "expected_fragment"),
    [
        ("short", "chef01", "between"),
        ("x" * 129, "chef01", "between"),
        ("mychef01password", "chef01", "login ID"),
        ("MYCHEF01PASSWORD", "chef01", "login ID"),
        ("aaaaaaaaaaaa", "chef01", "repetitive"),
        ("abababababab", "chef01", "repetitive"),
        ("bad-\ud800-password", "chef01", "not allowed"),
    ],
)
def test_weak_passwords_are_rejected(password, login_id, expected_fragment):
    assert expected_fragment in passwords.validate_new_password(password, login_id)


def test_non_string_password_is_rejected():
    assert passwords.validate_new_password(12345678901234) is not None


def test_good_password_is_accepted():
    assert passwords.validate_new_password("correct-horse-battery-9", "chef01") is None
