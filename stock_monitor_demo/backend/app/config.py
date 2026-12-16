"""Centralized, validated application configuration.

All settings come from environment variables. ``create_app`` may first load a
local ``.env`` file, but real environment variables always win. No secret ever
lives in source code, and error messages here name a variable but never print
its value.

The default environment is *production*. Development behaviour must be
requested explicitly with ``APP_ENV=development``, so a forgotten variable can
never silently weaken a deployment.
"""

from __future__ import annotations

import os
import secrets
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

__all__ = [
    "ConfigError",
    "BaseConfig",
    "DevelopmentConfig",
    "TestingConfig",
    "ProductionConfig",
    "get_config",
]


class ConfigError(RuntimeError):
    """Raised when configuration is missing, malformed, or unsafe."""


_PLACEHOLDER_MARKERS = (
    "change-me",
    "change_me",
    "changeme",
    "replace",
    "your-",
    "your_",
    "example",
    "placeholder",
)
_LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
_TRUE_VALUES = {"1", "true", "yes", "on"}
_FALSE_VALUES = {"0", "false", "no", "off"}


def _env_str(name: str, default: str | None = None, *, strip: bool = True) -> str | None:
    """Return an environment variable, treating an empty value as missing."""
    value = os.environ.get(name)
    if value is None:
        return default
    if strip:
        value = value.strip()
    return value if value != "" else default


def _env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    """Return an integer environment variable restricted to a safe range."""
    raw = _env_str(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{name} must be an integer.") from None
    if not minimum <= value <= maximum:
        raise ConfigError(f"{name} must be between {minimum} and {maximum}.")
    return value


def _env_decimal(name: str, default: str, minimum: str, maximum: str) -> Decimal:
    """Return a decimal number environment variable within a range."""
    raw = _env_str(name, default)
    try:
        value = Decimal(raw)
    except (InvalidOperation, ValueError, TypeError):
        raise ConfigError(f"{name} must be a number.") from None
    if not value.is_finite() or not Decimal(minimum) <= value <= Decimal(maximum):
        raise ConfigError(f"{name} must be between {minimum} and {maximum}.")
    return value


def _env_bool(name: str, default: bool) -> bool:
    """Return a boolean environment variable (true/false/1/0/yes/no/on/off)."""
    raw = _env_str(name)
    if raw is None:
        return default
    lowered = raw.lower()
    if lowered in _TRUE_VALUES:
        return True
    if lowered in _FALSE_VALUES:
        return False
    raise ConfigError(f"{name} must be true or false.")


def _looks_like_placeholder(value: str) -> bool:
    lowered = value.lower()
    return any(marker in lowered for marker in _PLACEHOLDER_MARKERS)


class BaseConfig:
    """Settings shared by every environment."""

    ENV_NAME = "base"
    DEBUG = False
    TESTING = False

    # Secure session cookies are the default; HTTP-only deployments must opt
    # out explicitly with SESSION_COOKIE_SECURE=false.
    DEFAULT_COOKIE_SECURE = True

    # Requests are small JSON documents. Anything larger is rejected (HTTP 413).
    MAX_CONTENT_LENGTH = 64 * 1024

    SESSION_COOKIE_NAME = "buffet_session"
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)

    # CSRF tokens stay valid for the whole session, so a dashboard left open
    # for hours keeps working. The token is still bound to the session.
    WTF_CSRF_ENABLED = True
    WTF_CSRF_TIME_LIMIT = None

    RATELIMIT_HEADERS_ENABLED = True

    def __init__(self) -> None:
        self.SECRET_KEY = self._load_secret_key()
        self.SESSION_COOKIE_SECURE = _env_bool(
            "SESSION_COOKIE_SECURE", self.DEFAULT_COOKIE_SECURE
        )
        self.ENABLE_HSTS = _env_bool("ENABLE_HSTS", self.SESSION_COOKIE_SECURE)

        # Number of reverse proxies (for example Nginx) in front of the app.
        # Used so the real client IP is seen for rate limiting and logs.
        self.TRUSTED_PROXY_COUNT = _env_int("TRUSTED_PROXY_COUNT", 0, 0, 5)

        log_level = (_env_str("LOG_LEVEL", "INFO") or "INFO").upper()
        if log_level not in _LOG_LEVELS:
            raise ConfigError("LOG_LEVEL must be one of " + ", ".join(_LOG_LEVELS) + ".")
        self.LOG_LEVEL = log_level

        self.RATELIMIT_STORAGE_URI = _env_str("RATELIMIT_STORAGE_URI", "memory://")
        self.RATELIMIT_DEFAULT = _env_str("RATELIMIT_DEFAULT", "300 per minute")

        self.DB_HOST = _env_str("DB_HOST")
        self.DB_PORT = _env_int("DB_PORT", 3306, 1, 65535)
        self.DB_NAME = _env_str("DB_NAME", "buffet_system")
        self.DB_USER = _env_str("DB_USER")
        self.DB_PASSWORD = _env_str("DB_PASSWORD", strip=False)
        self.DB_SSL_CA = _env_str("DB_SSL_CA")
        self.DB_POOL_SIZE = _env_int("DB_POOL_SIZE", 5, 1, 50)
        self.DB_CONNECT_TIMEOUT = _env_int("DB_CONNECT_TIMEOUT", 5, 1, 60)
        self.DB_READ_TIMEOUT = _env_int("DB_READ_TIMEOUT", 10, 1, 120)
        self.DB_WRITE_TIMEOUT = _env_int("DB_WRITE_TIMEOUT", 10, 1, 120)

        # Login protection: per-IP rate limit plus per-account lockout.
        self.LOGIN_RATE_LIMIT = _env_str("LOGIN_RATE_LIMIT", "10 per minute;60 per hour")
        self.LOGIN_MAX_FAILURES = _env_int("LOGIN_MAX_FAILURES", 5, 3, 20)
        self.LOGIN_LOCKOUT_MINUTES = _env_int("LOGIN_LOCKOUT_MINUTES", 15, 1, 1440)

        # Sensor (Raspberry Pi) endpoint protection and timestamp limits.
        self.SENSOR_RATE_LIMIT = _env_str("SENSOR_RATE_LIMIT", "120 per minute")
        self.SENSOR_AUTH_FAILURE_LIMIT = _env_str("SENSOR_AUTH_FAILURE_LIMIT", "10 per minute")
        self.SENSOR_MAX_FUTURE_SECONDS = _env_int("SENSOR_MAX_FUTURE_SECONDS", 120, 0, 3600)
        self.SENSOR_MAX_AGE_DAYS = _env_int("SENSOR_MAX_AGE_DAYS", 30, 1, 365)

        # A device is shown as offline when nothing (not even a heartbeat) has
        # arrived for this long. The Pi sends a heartbeat every 30-60 seconds.
        self.DEVICE_OFFLINE_SECONDS = _env_int("DEVICE_OFFLINE_SECONDS", 150, 30, 3600)
        # When a refill amount is worked out from the sensor, only readings from
        # the last N minutes (and after the previous refill) are considered.
        self.REFILL_LOOKBACK_MINUTES = _env_int("REFILL_LOOKBACK_MINUTES", 10, 1, 120)

        # Reports: day/month/hour boundaries use this time zone (the database
        # stores UTC). The offset from UTC must be a multiple of 30 minutes.
        self.REPORT_TIMEZONE = self._load_report_timezone()
        # A weight drop smaller than this between two readings is treated as
        # sensor noise and is not counted as food eaten.
        self.CONSUMPTION_MIN_DROP_G = _env_decimal("CONSUMPTION_MIN_DROP_G", "2", "0.1", "1000")
        self.REPORT_RATE_LIMIT = _env_str("REPORT_RATE_LIMIT", "30 per minute")

        self._validate()

    @staticmethod
    def _load_report_timezone() -> str:
        name = _env_str("REPORT_TIMEZONE", "Asia/Tokyo")
        try:
            zone = ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError, OSError):
            raise ConfigError(
                "REPORT_TIMEZONE must be a valid IANA time zone name such as Asia/Tokyo."
            ) from None
        offset = zone.utcoffset(datetime(2026, 1, 1)) or timedelta(0)
        if (offset.total_seconds() / 60) % 30 != 0:
            raise ConfigError("REPORT_TIMEZONE must have an offset that is a multiple of 30 minutes.")
        return name

    def _load_secret_key(self) -> str:
        key = _env_str("SECRET_KEY")
        if key is None:
            raise ConfigError("SECRET_KEY is required.")
        if len(key) < 32:
            raise ConfigError("SECRET_KEY must be at least 32 characters long.")
        if _looks_like_placeholder(key):
            raise ConfigError("SECRET_KEY still contains a placeholder value.")
        return key

    def _validate(self) -> None:
        """Hook for environment-specific safety checks."""


class DevelopmentConfig(BaseConfig):
    """Local development. Never use on the server."""

    ENV_NAME = "development"
    DEBUG = True
    DEFAULT_COOKIE_SECURE = False

    def _load_secret_key(self) -> str:
        # A random per-process key avoids any hardcoded secret. Sessions end
        # whenever the dev server restarts, which is acceptable for development.
        return _env_str("SECRET_KEY") or secrets.token_hex(32)


class TestingConfig(BaseConfig):
    """Automated tests. No database, CSRF off unless a test turns it on."""

    ENV_NAME = "testing"
    TESTING = True
    DEFAULT_COOKIE_SECURE = False
    WTF_CSRF_ENABLED = False

    def _load_secret_key(self) -> str:
        return "testing-only-secret-key-0123456789abcdef0123456789abcdef"


class ProductionConfig(BaseConfig):
    """Deployed server. Refuses to start when anything essential is unsafe."""

    ENV_NAME = "production"

    def _validate(self) -> None:
        missing = [
            name
            for name in ("DB_HOST", "DB_USER", "DB_PASSWORD")
            if not getattr(self, name)
        ]
        if missing:
            raise ConfigError(
                "Missing required environment variables: " + ", ".join(missing) + "."
            )
        if self.DB_USER.lower() == "root":
            raise ConfigError(
                "DB_USER must be a dedicated least-privilege account, not root."
            )
        if _looks_like_placeholder(self.DB_PASSWORD):
            raise ConfigError("DB_PASSWORD still contains a placeholder value.")


_CONFIGS: dict[str, type[BaseConfig]] = {
    "development": DevelopmentConfig,
    "testing": TestingConfig,
    "production": ProductionConfig,
}


def get_config(name: str | None = None) -> BaseConfig:
    """Build the configuration for ``name`` (or ``APP_ENV``, default production)."""
    resolved = (name or os.environ.get("APP_ENV") or "production").strip().lower()
    try:
        config_class = _CONFIGS[resolved]
    except KeyError:
        raise ConfigError(
            "APP_ENV must be one of: " + ", ".join(sorted(_CONFIGS)) + "."
        ) from None
    return config_class()
