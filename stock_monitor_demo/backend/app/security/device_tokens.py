"""Device (Raspberry Pi) token generation and comparison. Pure functions.

A device token is 256 bits of randomness, so a fast hash (SHA-256) is enough to
store it safely: unlike a human password it cannot be guessed or brute-forced.
The server keeps only the hash; the token itself lives only on the Pi.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets

DEVICE_CODE_PATTERN = re.compile(r"[A-Za-z0-9._-]{3,64}")

# Compared against when the device does not exist, so a known and an unknown
# device ID take the same time to reject.
DUMMY_HASH = hashlib.sha256(b"no-such-device-token").hexdigest()


def generate_token() -> str:
    """A new random device token (43 URL-safe characters)."""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """SHA-256 hex digest of the token."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def tokens_match(stored_hash: str, token: str) -> bool:
    """Constant-time comparison of a presented token with the stored hash."""
    try:
        return hmac.compare_digest(stored_hash, hash_token(token))
    except TypeError:
        return False
