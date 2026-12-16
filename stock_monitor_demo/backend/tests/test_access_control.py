"""Role-based authorization and deny-by-default."""

from __future__ import annotations

import pytest

PASSWORD = "correct-horse-battery-9"
PROTECTED = [
    "/api/v1/_test/any-user",
    "/api/v1/_test/manager-only",
    "/api/v1/_test/chef-only",
]


def log_in(client, backend, role):
    login_id = f"{role}01"
    backend.make_user(login_id, PASSWORD, role)
    response = client.post(
        "/api/v1/auth/login", json={"login_id": login_id, "password": PASSWORD}
    )
    assert response.status_code == 200


@pytest.mark.parametrize("path", PROTECTED)
def test_anonymous_users_get_401(client, path):
    response = client.get(path)
    assert response.status_code == 401
    assert response.get_json()["error"]["code"] == "unauthorized"


def test_chef_can_use_chef_and_shared_endpoints(client, backend):
    log_in(client, backend, "chef")
    assert client.get("/api/v1/_test/any-user").status_code == 200
    assert client.get("/api/v1/_test/chef-only").status_code == 200


def test_chef_cannot_use_manager_endpoints(client, backend):
    log_in(client, backend, "chef")
    response = client.get("/api/v1/_test/manager-only")
    assert response.status_code == 403
    assert response.get_json()["error"]["code"] == "forbidden"


def test_manager_can_use_manager_and_shared_endpoints(client, backend):
    log_in(client, backend, "manager")
    assert client.get("/api/v1/_test/any-user").status_code == 200
    assert client.get("/api/v1/_test/manager-only").status_code == 200


def test_manager_cannot_use_chef_only_endpoints(client, backend):
    log_in(client, backend, "manager")
    assert client.get("/api/v1/_test/chef-only").status_code == 403


def test_denied_access_is_logged(client, backend, caplog):
    log_in(client, backend, "chef")
    with caplog.at_level("WARNING"):
        client.get("/api/v1/_test/manager-only")
    assert "Access denied" in caplog.text


@pytest.mark.parametrize("role", [None, "chef", "manager"])
def test_endpoint_without_a_policy_is_denied_for_everyone(client, backend, role, caplog):
    if role:
        log_in(client, backend, role)
    with caplog.at_level("ERROR"):
        response = client.get("/api/v1/_test/no-policy")
    assert response.status_code == 403
    assert "should never be reachable" not in response.get_data(as_text=True)
    assert "no access policy" in caplog.text


def test_public_endpoints_need_no_login(client):
    assert client.get("/healthz").status_code == 200
    assert client.get("/api/v1/_test/ping").status_code == 200


def test_static_files_are_not_blocked_by_the_policy(client):
    # The file does not exist, so 404 (not 401/403) proves the policy let it through.
    assert client.get("/static/nothing.css").status_code == 404


def test_unknown_urls_stay_404_for_anonymous_users(client):
    assert client.get("/api/v1/does-not-exist").status_code == 404


def test_roles_required_rejects_unknown_roles():
    from app.security.access import roles_required

    with pytest.raises(ValueError):
        roles_required("admin")
    with pytest.raises(ValueError):
        roles_required()
