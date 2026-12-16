"""Centralized error handling, CSRF protection and rate limiting."""

from __future__ import annotations

from flask import jsonify

from app.extensions import limiter
from app.security.access import public


def test_unknown_api_route_returns_json_404(client):
    response = client.get("/api/v1/does-not-exist")
    body = response.get_json()
    assert response.status_code == 404
    assert body["error"]["code"] == "not_found"
    assert body["error"]["request_id"] == response.headers["X-Request-ID"]


def test_unknown_page_returns_plain_text_404(client):
    response = client.get("/no-such-page")
    assert response.status_code == 404
    assert response.mimetype == "text/plain"


def test_wrong_method_returns_405_with_allow_header(client):
    response = client.post("/healthz")
    assert response.status_code == 405
    assert "GET" in response.headers["Allow"]


def test_invalid_json_returns_400(client):
    response = client.post(
        "/api/v1/_test/echo", data="{not valid json", content_type="application/json"
    )
    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "bad_request"


def test_wrong_content_type_returns_415(client):
    response = client.post(
        "/api/v1/_test/echo", data="hello", content_type="text/plain"
    )
    assert response.status_code == 415
    assert response.get_json()["error"]["code"] == "unsupported_media_type"


def test_oversized_body_returns_413(make_app):
    client = make_app(MAX_CONTENT_LENGTH=100).test_client()
    response = client.post("/api/v1/_test/echo", json={"padding": "x" * 500})
    assert response.status_code == 413
    assert response.get_json()["error"]["code"] == "payload_too_large"


def test_valid_json_is_accepted(client):
    response = client.post("/api/v1/_test/echo", json={"weight": 12.5})
    assert response.status_code == 200
    assert response.get_json() == {"received": {"weight": 12.5}}


def test_unexpected_exception_returns_generic_500(client):
    response = client.get("/api/v1/_test/boom")
    text = response.get_data(as_text=True)
    assert response.status_code == 500
    assert response.get_json()["error"]["code"] == "internal_error"
    assert "secret-internal-detail" not in text
    assert "Traceback" not in text


def test_unexpected_exception_is_logged_with_details(client, caplog):
    with caplog.at_level("ERROR"):
        client.get("/api/v1/_test/boom")
    assert "secret-internal-detail" in caplog.text


def test_api_error_uses_its_own_status_and_message(client):
    response = client.get("/api/v1/_test/api-error")
    assert response.status_code == 409
    assert response.get_json()["error"] == {
        "code": "conflict",
        "message": "That item already exists.",
        "request_id": response.headers["X-Request-ID"],
    }


def test_database_unavailable_returns_503_without_internal_detail(client):
    response = client.get("/api/v1/_test/db-down")
    text = response.get_data(as_text=True)
    assert response.status_code == 503
    assert response.get_json()["error"]["code"] == "service_unavailable"
    assert "password" not in text
    assert "buffet_app" not in text


def test_post_without_csrf_token_is_rejected(make_app):
    client = make_app(WTF_CSRF_ENABLED=True).test_client()
    response = client.post("/api/v1/_test/echo", json={"a": 1})
    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "csrf_failed"


def test_post_with_valid_csrf_token_is_accepted(make_app):
    client = make_app(WTF_CSRF_ENABLED=True).test_client()
    token = client.get("/api/v1/_test/csrf-token").get_json()["token"]
    response = client.post(
        "/api/v1/_test/echo", json={"a": 1}, headers={"X-CSRFToken": token}
    )
    assert response.status_code == 200


def test_post_with_wrong_csrf_token_is_rejected(make_app):
    client = make_app(WTF_CSRF_ENABLED=True).test_client()
    client.get("/api/v1/_test/csrf-token")
    response = client.post(
        "/api/v1/_test/echo", json={"a": 1}, headers={"X-CSRFToken": "forged"}
    )
    assert response.status_code == 400


def test_rate_limit_returns_json_429(make_app):
    app = make_app()

    @app.get("/api/v1/_test/limited")
    @public
    @limiter.limit("2 per minute")
    def limited():
        return jsonify(ok=True)

    client = app.test_client()
    assert client.get("/api/v1/_test/limited").status_code == 200
    assert client.get("/api/v1/_test/limited").status_code == 200
    response = client.get("/api/v1/_test/limited")
    assert response.status_code == 429
    assert response.get_json()["error"]["code"] == "rate_limited"
