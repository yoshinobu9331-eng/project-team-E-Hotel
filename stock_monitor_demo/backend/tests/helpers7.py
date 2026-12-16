"""Small helpers shared by the Phase 7 tests."""

from __future__ import annotations

PASSWORD = "correct-horse-battery-9"


def log_in(client, backend, role: str = "chef") -> int:
    """Create a user with this role, log in, and return the user ID."""
    login_id = f"{role}01"
    user_id = backend.make_user(login_id, PASSWORD, role)
    response = client.post(
        "/api/v1/auth/login", json={"login_id": login_id, "password": PASSWORD}
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    return user_id


def field_errors(response) -> dict[str, str]:
    """The per-field validation messages of a 400 response."""
    assert response.status_code == 400, response.get_data(as_text=True)
    body = response.get_json()["error"]
    assert body["code"] == "validation_error"
    return body["details"]["fields"]
