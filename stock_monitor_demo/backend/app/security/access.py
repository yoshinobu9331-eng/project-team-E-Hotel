"""Access control with deny-by-default.

Every endpoint must declare who may call it, using exactly one decorator
placed BELOW the route decorator:

    @bp.get("/something")
    @roles_required("manager")
    def something(): ...

* ``@public``                 anyone, no login (login page, health checks)
* ``@login_required``         any logged-in chef or manager
* ``@roles_required("x")``    only the listed roles
* ``@device_required``        only an authenticated Raspberry Pi (device headers)
* ``@page_roles_required("x")``  like ``roles_required`` for an HTML PAGE: instead of a
                              JSON error, a visitor who is not logged in is redirected to
                              /login and one with the wrong role to their own dashboard

An endpoint with NO decorator is refused for everyone (HTTP 403) and an error
is logged. A forgotten decorator therefore can never expose data.

For staff (``@public``, ``@login_required``, ``@roles_required``) the
decorators only record the policy, and a single ``before_request`` hook enforces
it, so there is one place to audit. The user is re-read from the database on
every request, so deactivating an account or changing its role takes effect
immediately, even for sessions that are already open.

``@device_required`` is different on purpose. Flask-Limiter runs limits
declared with ``@limiter.limit`` only when the view function is entered, which
is AFTER every ``before_request`` hook. If devices were authenticated in the
hook, a request with bad credentials would be refused before the rate limiter
ever saw it, and the "too many failed authentications" limit would never
trigger. So ``device_required`` wraps the view itself and authenticates when
the view is entered. It MUST be the decorator closest to the function, below
every ``@limiter.limit``:

    @bp.post("/weight")
    @limiter.limit(...)        # runs first
    @device_required           # then authenticates
    def submit(): ...
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from functools import wraps
from dataclasses import dataclass
from typing import Any, TypeVar

from flask import Flask, current_app, g, redirect, request, session
from werkzeug.wrappers import Response as WerkzeugResponse

from app.constants import DASHBOARD_PATHS, LOGIN_PATH, ROLES
from app.exceptions import ApiError
from app.security import device_auth
from app.services import auth_service
from app.services.auth_service import AuthenticatedUser

logger = logging.getLogger(__name__)

SESSION_USER_KEY = "uid"
_POLICY_ATTRIBUTE = "_access_policy"

_View = TypeVar("_View", bound=Callable[..., Any])


@dataclass(frozen=True)
class AccessPolicy:
    public: bool = False
    device: bool = False
    roles: frozenset[str] = frozenset()
    page: bool = False  # an HTML page: refuse by redirecting instead of with JSON


def _attach(view: _View, policy: AccessPolicy) -> _View:
    setattr(view, _POLICY_ATTRIBUTE, policy)
    return view


def public(view: _View) -> _View:
    """Anyone may call this endpoint."""
    return _attach(view, AccessPolicy(public=True))


def login_required(view: _View) -> _View:
    """Any logged-in user (chef or manager) may call this endpoint."""
    return _attach(view, AccessPolicy(roles=ROLES))


def roles_required(*roles: str) -> Callable[[_View], _View]:
    """Only users with one of ``roles`` may call this endpoint."""
    if not roles or not set(roles) <= ROLES:
        raise ValueError("roles_required needs one or more of: " + ", ".join(sorted(ROLES)))
    policy = AccessPolicy(roles=frozenset(roles))

    def decorator(view: _View) -> _View:
        return _attach(view, policy)

    return decorator


def page_roles_required(*roles: str) -> Callable[[_View], _View]:
    """Only users with one of ``roles`` may open this HTML page.

    The refusal is a redirect (never to an address taken from the request, so
    there is no open redirect): to /login when nobody is logged in, or to the
    visitor's own dashboard when their role does not match.
    """
    if not roles or not set(roles) <= ROLES:
        raise ValueError("page_roles_required needs one or more of: " + ", ".join(sorted(ROLES)))
    policy = AccessPolicy(roles=frozenset(roles), page=True)

    def decorator(view: _View) -> _View:
        return _attach(view, policy)

    return decorator


def device_required(view: _View) -> _View:
    """Only a Raspberry Pi presenting valid device credentials may call this.

    Authentication happens when the view is entered (see the module docstring),
    and staff sessions are ignored. Place it below every ``@limiter.limit``.
    """

    @wraps(view)
    def authenticated_view(*args: Any, **kwargs: Any) -> Any:
        g.current_device = device_auth.authenticate_request()
        return view(*args, **kwargs)

    return _attach(authenticated_view, AccessPolicy(device=True))  # type: ignore[return-value]


def current_user() -> AuthenticatedUser | None:
    """The logged-in user for this request (loaded once, then cached on ``g``)."""
    if g.get("current_user_loaded"):
        return g.get("current_user")
    g.current_user_loaded = True
    g.current_user = _load_user_from_session()
    return g.current_user


def _load_user_from_session() -> AuthenticatedUser | None:
    user_id = session.get(SESSION_USER_KEY)
    if not isinstance(user_id, int) or isinstance(user_id, bool):
        return None
    user = auth_service.get_active_user(user_id)
    if user is None:
        # Account removed or deactivated: end the stale session.
        session.clear()
    return user


def _forbidden() -> ApiError:
    return ApiError(403, "forbidden", "You do not have permission to perform this action.")


def register_access_control(app: Flask) -> None:
    """Install the single hook that enforces every endpoint's access policy."""

    @app.before_request
    def enforce_access_policy() -> WerkzeugResponse | None:
        endpoint = request.endpoint
        # No endpoint means the URL or method did not match: Flask answers 404/405.
        # Flask's built-in static-file route serves only public assets.
        if endpoint is None or endpoint == "static":
            return None

        view = current_app.view_functions.get(endpoint)
        policy: AccessPolicy | None = getattr(view, _POLICY_ATTRIBUTE, None)

        if policy is None:
            logger.error("Endpoint %r has no access policy; request denied.", endpoint)
            raise _forbidden()
        if policy.public:
            return None
        if policy.device:
            # Authenticated by the device_required wrapper when the view is
            # entered, after the rate limiter has run. Sessions are never used.
            return None

        user = current_user()
        if user is None:
            if policy.page:
                return redirect(LOGIN_PATH)
            raise ApiError(401, "unauthorized", "Authentication is required.")
        if user.role not in policy.roles:
            if policy.page:
                return redirect(DASHBOARD_PATHS[user.role])
            logger.warning(
                "Access denied: user %s (%s) tried %s %r",
                user.id,
                user.role,
                request.method,
                request.path,
            )
            raise _forbidden()
        return None
