"""Shared test fixtures."""

from __future__ import annotations

import pytest
from fake_backend import (
    Backend,
    FakeAuditLog,
    FakeClock,
    FakeSensorStore,
    FakeUserStore,
    fake_transaction,
)
from flask import jsonify, request
from flask_wtf.csrf import generate_csrf

from app import create_app, timeutil
from app.exceptions import ApiError, DatabaseUnavailableError
from app.extensions import limiter
from app.repositories import audit_repo, db, device_repo, food_repo, user_repo, weight_repo
from app.security.access import login_required, public, roles_required

_CONFIG_ENV_NAMES = (
    "APP_ENV",
    "SECRET_KEY",
    "SESSION_COOKIE_SECURE",
    "ENABLE_HSTS",
    "TRUSTED_PROXY_COUNT",
    "LOG_LEVEL",
    "RATELIMIT_STORAGE_URI",
    "RATELIMIT_DEFAULT",
    "LOGIN_RATE_LIMIT",
    "LOGIN_MAX_FAILURES",
    "LOGIN_LOCKOUT_MINUTES",
    "SENSOR_RATE_LIMIT",
    "SENSOR_AUTH_FAILURE_LIMIT",
    "SENSOR_MAX_FUTURE_SECONDS",
    "SENSOR_MAX_AGE_DAYS",
    "DEVICE_OFFLINE_SECONDS",
    "REFILL_LOOKBACK_MINUTES",
    "DB_HOST",
    "DB_PORT",
    "DB_NAME",
    "DB_USER",
    "DB_PASSWORD",
    "DB_SSL_CA",
    "DB_POOL_SIZE",
    "DB_CONNECT_TIMEOUT",
    "DB_READ_TIMEOUT",
    "DB_WRITE_TIMEOUT",
)


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    """Make sure a developer's real environment never leaks into the tests."""
    for name in _CONFIG_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)


def _register_test_routes(app) -> None:
    """Small routes that exercise the shared infrastructure.

    Each declares an access policy, exactly like real endpoints must.
    """

    @app.get("/api/v1/_test/ping")
    @public
    def ping():
        return jsonify(ok=True)

    @app.post("/api/v1/_test/echo")
    @public
    def echo():
        return jsonify(received=request.get_json())

    @app.get("/api/v1/_test/boom")
    @public
    def boom():
        raise RuntimeError("secret-internal-detail")

    @app.get("/api/v1/_test/api-error")
    @public
    def api_error():
        raise ApiError(409, "conflict", "That item already exists.")

    @app.get("/api/v1/_test/db-down")
    @public
    def db_down():
        raise DatabaseUnavailableError("mysql password rejected for user buffet_app")

    @app.get("/api/v1/_test/csrf-token")
    @public
    def csrf_token():
        return jsonify(token=generate_csrf())

    @app.get("/api/v1/_test/any-user")
    @login_required
    def any_user():
        return jsonify(ok=True)

    @app.get("/api/v1/_test/manager-only")
    @roles_required("manager")
    def manager_only():
        return jsonify(ok=True)

    @app.get("/api/v1/_test/chef-only")
    @roles_required("chef")
    def chef_only():
        return jsonify(ok=True)

    @app.get("/api/v1/_test/no-policy")
    def no_policy():  # deliberately has no access decorator
        return jsonify(secret="should never be reachable")


@pytest.fixture
def make_app():
    """Factory for a testing app, optionally with config overrides."""

    def _make(**overrides):
        application = create_app("testing", overrides or None)
        _register_test_routes(application)
        limiter.reset()
        return application

    return _make


@pytest.fixture
def app(make_app):
    return make_app()


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def backend(monkeypatch):
    """Replace the database layer with in-memory fakes and a controllable clock."""
    store = FakeUserStore()
    audit = FakeAuditLog()
    clock = FakeClock()
    for name in (
        "get_by_login_id_for_update",
        "get_by_id",
        "record_login_success",
        "record_login_failure",
        "create_user",
    ):
        monkeypatch.setattr(user_repo, name, getattr(store, name))
    monkeypatch.setattr(audit_repo, "insert_audit_log", audit.insert_audit_log)
    monkeypatch.setattr(db, "transaction", fake_transaction)
    monkeypatch.setattr(db, "get_connection", fake_transaction)
    monkeypatch.setattr(timeutil, "utcnow", clock)
    return Backend(store, audit, clock)


@pytest.fixture
def sensor(backend, monkeypatch):
    """In-memory devices, foods and weight records with real rollback behaviour."""
    store = FakeSensorStore()
    for name in ("get_by_code", "claim_sequence", "create_device", "replace_token"):
        monkeypatch.setattr(device_repo, name, getattr(store, name))
    monkeypatch.setattr(food_repo, "get_active_by_id", store.get_active_by_id)
    monkeypatch.setattr(weight_repo, "insert_weight_record", store.insert_weight_record)
    monkeypatch.setattr(db, "transaction", store.transaction)
    monkeypatch.setattr(db, "get_connection", store.transaction)
    return store


@pytest.fixture
def phase7(backend, monkeypatch):
    """Users + audit + clock (``backend``) plus dishes, refills and headcount in memory."""
    import fake_phase7

    store = fake_phase7.FakeStore(backend.store)
    fake_phase7.install(monkeypatch, store)
    return store
