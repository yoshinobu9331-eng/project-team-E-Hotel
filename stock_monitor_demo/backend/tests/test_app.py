"""Health endpoints and response security headers."""

from __future__ import annotations

import re


def test_liveness_returns_ok(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.get_json() == {"status": "ok"}


def test_security_headers_are_present(client):
    response = client.get("/healthz")
    headers = response.headers
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
    assert "script-src 'self'" in headers["Content-Security-Policy"]
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["X-Frame-Options"] == "DENY"
    assert headers["Referrer-Policy"] == "no-referrer"
    assert headers["Cache-Control"] == "no-store"


def test_every_response_has_a_server_generated_request_id(client):
    response = client.get("/healthz", headers={"X-Request-ID": "attacker-chosen"})
    request_id = response.headers["X-Request-ID"]
    assert re.fullmatch(r"[0-9a-f]{32}", request_id)
    assert request_id != "attacker-chosen"


def test_hsts_is_sent_only_over_https_when_enabled(make_app):
    client = make_app(ENABLE_HSTS=True).test_client()
    secure = client.get("/healthz", base_url="https://localhost")
    insecure = client.get("/healthz", base_url="http://localhost")
    assert "max-age=" in secure.headers["Strict-Transport-Security"]
    assert "Strict-Transport-Security" not in insecure.headers


def test_hsts_is_not_sent_when_disabled(make_app):
    client = make_app(ENABLE_HSTS=False).test_client()
    response = client.get("/healthz", base_url="https://localhost")
    assert "Strict-Transport-Security" not in response.headers


def test_readiness_is_503_without_leaking_details_when_database_missing(client):
    response = client.get("/readyz")
    assert response.status_code == 503
    assert response.get_json() == {"status": "unavailable"}


def test_readiness_is_ok_when_database_check_passes(app, client, monkeypatch):
    monkeypatch.setattr("app.health.check_database", lambda: None)
    response = client.get("/readyz")
    assert response.status_code == 200
    assert response.get_json() == {"status": "ready"}
