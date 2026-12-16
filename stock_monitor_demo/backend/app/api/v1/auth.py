"""Authentication endpoints.

POST /api/v1/auth/login   public, rate limited, CSRF protected
POST /api/v1/auth/logout  any logged-in user
GET  /api/v1/auth/me      any logged-in user
GET  /api/v1/auth/csrf    public; returns a CSRF token for the next POST

Sessions are signed, HttpOnly cookies that hold only the user ID. The role is
read from the database on every request (see ``app.security.access``).
"""

from __future__ import annotations

from flask import Blueprint, Response, current_app, jsonify, request, session
from flask_wtf.csrf import generate_csrf

from app.api.helpers import read_json_object
from app.constants import DASHBOARD_PATHS
from app.exceptions import ApiError
from app.extensions import limiter
from app.schemas.auth_schema import parse_login
from app.security.access import (
    SESSION_USER_KEY,
    current_user,
    login_required,
    public,
)
from app.services import auth_service

auth_bp = Blueprint("auth", __name__, url_prefix="/api/v1/auth")

_INVALID_CREDENTIALS = (
    "Invalid ID or password, or the account is temporarily locked. Try again later."
)


@auth_bp.get("/csrf")
@public
def get_csrf_token() -> Response:
    """Return a CSRF token bound to the caller's session."""
    return jsonify(csrf_token=generate_csrf())


@auth_bp.post("/login")
@public
@limiter.limit(lambda: current_app.config["LOGIN_RATE_LIMIT"])
def login() -> Response:
    """Log in with an ID and password; the role decides the dashboard."""
    credentials = parse_login(read_json_object())
    policy = auth_service.LoginPolicy(
        max_failures=current_app.config["LOGIN_MAX_FAILURES"],
        lockout_minutes=current_app.config["LOGIN_LOCKOUT_MINUTES"],
    )
    user = auth_service.authenticate(
        credentials.login_id,
        credentials.password,
        policy=policy,
        client_ip=request.remote_addr,
    )
    if user is None:
        raise ApiError(401, "invalid_credentials", _INVALID_CREDENTIALS)

    # A fresh session on every login prevents session fixation.
    session.clear()
    session[SESSION_USER_KEY] = user.id
    session.permanent = True
    return jsonify(
        user={"login_id": user.login_id, "role": user.role},
        redirect=DASHBOARD_PATHS[user.role],
        csrf_token=generate_csrf(),
    )


@auth_bp.post("/logout")
@login_required
def logout() -> Response:
    """End the session."""
    user = current_user()
    if user is not None:
        auth_service.record_logout(user.id, request.remote_addr)
    session.clear()
    return jsonify(status="logged_out")


@auth_bp.get("/me")
@login_required
def me() -> Response:
    """Return the logged-in user."""
    user = current_user()
    return jsonify(user={"login_id": user.login_id, "role": user.role})
