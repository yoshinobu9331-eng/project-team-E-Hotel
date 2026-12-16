"""Login, logout, sessions, lockout, CSRF and rate limiting."""

from __future__ import annotations

from app.security import passwords

PASSWORD = "correct-horse-battery-9"
WRONG = "definitely-wrong-pass-1"
GENERIC_MESSAGE = "Invalid ID or password, or the account is temporarily locked. Try again later."


def login(client, login_id="chef01", password=PASSWORD):
    return client.post(
        "/api/v1/auth/login", json={"login_id": login_id, "password": password}
    )


# ---- successful login ------------------------------------------------------------
def test_chef_login_returns_chef_dashboard(client, backend):
    backend.make_user("chef01", PASSWORD, "chef")
    response = login(client)
    body = response.get_json()
    assert response.status_code == 200
    assert body["user"] == {"login_id": "chef01", "role": "chef"}
    assert body["redirect"] == "/chef"
    assert body["csrf_token"]


def test_manager_login_returns_manager_dashboard(client, backend):
    backend.make_user("manager01", PASSWORD, "manager")
    response = login(client, "manager01")
    assert response.status_code == 200
    assert response.get_json()["redirect"] == "/manager"


def test_login_response_never_contains_hash_or_password(client, backend):
    backend.make_user("chef01", PASSWORD, "chef")
    text = login(client).get_data(as_text=True)
    assert "argon2" not in text
    assert PASSWORD not in text


def test_login_id_is_case_insensitive(client, backend):
    backend.make_user("Chef01", PASSWORD, "chef")
    assert login(client, "chef01").status_code == 200


def test_successful_login_is_audited(client, backend):
    user_id = backend.make_user("chef01", PASSWORD, "chef")
    login(client)
    assert backend.audit.entries[-1]["action"] == "login_success"
    assert backend.audit.entries[-1]["user_id"] == user_id


# ---- failures never reveal why ---------------------------------------------------
def test_wrong_password_returns_generic_401(client, backend):
    backend.make_user("chef01", PASSWORD, "chef")
    response = login(client, password=WRONG)
    assert response.status_code == 401
    assert response.get_json()["error"]["code"] == "invalid_credentials"
    assert response.get_json()["error"]["message"] == GENERIC_MESSAGE


def test_unknown_id_looks_identical_to_wrong_password(client, backend):
    backend.make_user("chef01", PASSWORD, "chef")
    unknown = login(client, "nobody99", WRONG)
    wrong = login(client, "chef01", WRONG)
    assert unknown.status_code == wrong.status_code == 401
    assert unknown.get_json()["error"]["code"] == wrong.get_json()["error"]["code"]
    assert unknown.get_json()["error"]["message"] == wrong.get_json()["error"]["message"]


def test_inactive_account_cannot_log_in(client, backend):
    backend.make_user("chef01", PASSWORD, "chef", is_active=False)
    response = login(client)
    assert response.status_code == 401
    assert response.get_json()["error"]["message"] == GENERIC_MESSAGE


def test_dummy_hash_runs_for_unknown_locked_and_inactive_accounts(client, backend, monkeypatch):
    calls = []
    monkeypatch.setattr(passwords, "burn_verification_time", lambda pw: calls.append(pw))
    backend.make_user("inactive1", PASSWORD, "chef", is_active=False)
    backend.make_user(
        "locked001", PASSWORD, "chef", locked_until=backend.clock.now.replace(year=2030)
    )
    login(client, "nobody99", WRONG)
    login(client, "inactive1", PASSWORD)
    login(client, "locked001", PASSWORD)
    assert len(calls) == 3


def test_audit_log_never_stores_what_was_typed(client, backend):
    backend.make_user("chef01", PASSWORD, "chef")
    login(client, "ghost-user", "wrong-password-zzz")
    login(client, "chef01", "wrong-password-zzz")
    recorded = str(backend.audit.entries)
    assert "wrong-password-zzz" not in recorded
    assert "ghost-user" not in recorded


# ---- lockout ---------------------------------------------------------------------
def test_account_locks_after_five_failures_even_for_the_right_password(client, backend):
    user_id = backend.make_user("chef01", PASSWORD, "chef")
    for _ in range(5):
        assert login(client, password=WRONG).status_code == 401
    assert backend.store.rows[user_id]["locked_until"] is not None
    assert login(client).status_code == 401
    assert "account_locked" in backend.audit.actions()
    assert "login_blocked" in backend.audit.actions()


def test_four_failures_do_not_lock_the_account(client, backend):
    user_id = backend.make_user("chef01", PASSWORD, "chef")
    for _ in range(4):
        login(client, password=WRONG)
    assert backend.store.rows[user_id]["locked_until"] is None
    assert login(client).status_code == 200


def test_successful_login_resets_the_failure_counter(client, backend):
    user_id = backend.make_user("chef01", PASSWORD, "chef")
    for _ in range(3):
        login(client, password=WRONG)
    assert backend.store.rows[user_id]["failed_login_count"] == 3
    assert login(client).status_code == 200
    assert backend.store.rows[user_id]["failed_login_count"] == 0


def test_lock_expires_by_itself(client, backend):
    user_id = backend.make_user("chef01", PASSWORD, "chef")
    for _ in range(5):
        login(client, password=WRONG)
    backend.clock.advance(minutes=14)
    assert login(client).status_code == 401  # still locked
    backend.clock.advance(minutes=2)
    assert login(client).status_code == 200
    assert backend.store.rows[user_id]["locked_until"] is None
    assert backend.store.rows[user_id]["failed_login_count"] == 0


def test_counting_restarts_after_an_expired_lock(client, backend):
    user_id = backend.make_user("chef01", PASSWORD, "chef")
    for _ in range(5):
        login(client, password=WRONG)
    backend.clock.advance(minutes=16)
    login(client, password=WRONG)
    assert backend.store.rows[user_id]["failed_login_count"] == 1
    assert backend.store.rows[user_id]["locked_until"] is None


def test_lockout_settings_come_from_configuration(make_app, backend):
    client = make_app(LOGIN_MAX_FAILURES=3).test_client()
    user_id = backend.make_user("chef01", PASSWORD, "chef")
    for _ in range(3):
        login(client, password=WRONG)
    assert backend.store.rows[user_id]["locked_until"] is not None


# ---- rate limiting ---------------------------------------------------------------
def test_login_endpoint_is_rate_limited_per_client(make_app, backend):
    client = make_app(LOGIN_RATE_LIMIT="3 per minute").test_client()
    backend.make_user("chef01", PASSWORD, "chef")
    for _ in range(3):
        assert login(client, password=WRONG).status_code == 401
    response = login(client)
    assert response.status_code == 429
    assert response.get_json()["error"]["code"] == "rate_limited"


# ---- sessions --------------------------------------------------------------------
def test_login_starts_a_fresh_session(client, backend):
    user_id = backend.make_user("chef01", PASSWORD, "chef")
    with client.session_transaction() as session:
        session["planted"] = "attacker-value"
    login(client)
    with client.session_transaction() as session:
        assert "planted" not in session
        assert session["uid"] == user_id


def test_session_cookie_is_httponly_and_samesite(client, backend):
    backend.make_user("chef01", PASSWORD, "chef")
    cookie = login(client).headers.get("Set-Cookie")
    assert "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie
    assert "Secure" not in cookie


def test_session_cookie_is_secure_when_configured(make_app, backend):
    client = make_app(SESSION_COOKIE_SECURE=True).test_client()
    backend.make_user("chef01", PASSWORD, "chef")
    assert "Secure" in login(client).headers.get("Set-Cookie")


def test_me_requires_login(client):
    response = client.get("/api/v1/auth/me")
    assert response.status_code == 401
    assert response.get_json()["error"]["code"] == "unauthorized"


def test_me_returns_the_logged_in_user(client, backend):
    backend.make_user("chef01", PASSWORD, "chef")
    login(client)
    response = client.get("/api/v1/auth/me")
    assert response.get_json()["user"] == {"login_id": "chef01", "role": "chef"}


def test_logout_ends_the_session_and_is_audited(client, backend):
    backend.make_user("chef01", PASSWORD, "chef")
    login(client)
    assert client.post("/api/v1/auth/logout").status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 401
    assert backend.audit.actions()[-1] == "logout"


def test_logout_requires_login(client):
    assert client.post("/api/v1/auth/logout").status_code == 401


def test_deactivated_user_loses_access_immediately(client, backend):
    user_id = backend.make_user("chef01", PASSWORD, "chef")
    login(client)
    backend.store.rows[user_id]["is_active"] = False
    assert client.get("/api/v1/auth/me").status_code == 401
    with client.session_transaction() as session:
        assert "uid" not in session


def test_role_change_takes_effect_on_the_next_request(client, backend):
    user_id = backend.make_user("chef01", PASSWORD, "chef")
    login(client)
    assert client.get("/api/v1/_test/manager-only").status_code == 403
    backend.store.rows[user_id]["role"] = "manager"
    assert client.get("/api/v1/_test/manager-only").status_code == 200


def test_forged_session_values_are_ignored_without_touching_the_database(client, backend):
    for forged in ("1 OR 1=1", True, 1.5, None, [1], {"id": 1}):
        with client.session_transaction() as session:
            session["uid"] = forged
        assert client.get("/api/v1/auth/me").status_code == 401
    assert backend.store.lookups_by_id == 0


def test_garbage_session_cookie_is_treated_as_anonymous(client):
    client.set_cookie("buffet_session", "not-a-valid-signed-cookie")
    assert client.get("/api/v1/auth/me").status_code == 401


# ---- CSRF ------------------------------------------------------------------------
def test_login_without_csrf_token_is_rejected(make_app, backend):
    client = make_app(WTF_CSRF_ENABLED=True).test_client()
    backend.make_user("chef01", PASSWORD, "chef")
    response = login(client)
    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "csrf_failed"


def test_full_csrf_login_logout_flow(make_app, backend):
    client = make_app(WTF_CSRF_ENABLED=True).test_client()
    backend.make_user("chef01", PASSWORD, "chef")

    token = client.get("/api/v1/auth/csrf").get_json()["csrf_token"]
    response = client.post(
        "/api/v1/auth/login",
        json={"login_id": "chef01", "password": PASSWORD},
        headers={"X-CSRFToken": token},
    )
    assert response.status_code == 200

    # Logging in replaced the session, so the login response carries a new token.
    new_token = response.get_json()["csrf_token"]
    assert client.post("/api/v1/auth/logout").status_code == 400
    assert (
        client.post("/api/v1/auth/logout", headers={"X-CSRFToken": new_token}).status_code
        == 200
    )


def test_database_outage_during_login_is_503_not_401(client, backend, monkeypatch):
    from app.exceptions import DatabaseUnavailableError

    def broken(*args, **kwargs):
        raise DatabaseUnavailableError("down")

    monkeypatch.setattr("app.repositories.user_repo.get_by_login_id_for_update", broken)
    response = login(client)
    assert response.status_code == 503
    assert response.get_json()["error"]["code"] == "service_unavailable"
