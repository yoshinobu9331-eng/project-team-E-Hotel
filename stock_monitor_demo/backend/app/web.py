"""HTML pages: login, chef dashboard, manager dashboard.

The pages are plain Jinja2 templates plus static files; all data arrives
through the JSON API with fetch(). Access is enforced by the single access
hook (see app/security/access.py), exactly like the API:

    /            redirects to the user's dashboard, or to /login
    /login       public (a logged-in visitor is sent on to their dashboard)
    /chef        chef only
    /manager     manager only

A visitor who is not logged in, or who has the wrong role, is redirected; the
redirect targets are fixed in app/constants.py and never come from the request.
"""

from __future__ import annotations

from flask import Blueprint, redirect, render_template
from werkzeug.wrappers import Response as WerkzeugResponse

from app.constants import DASHBOARD_PATHS, LOGIN_PATH, ROLE_CHEF, ROLE_MANAGER
from app.security.access import current_user, page_roles_required, public

web_bp = Blueprint("web", __name__)


@web_bp.get("/")
@public
def index() -> WerkzeugResponse:
    user = current_user()
    return redirect(DASHBOARD_PATHS[user.role] if user else LOGIN_PATH)


@web_bp.get(LOGIN_PATH)
@public
def login_page() -> str | WerkzeugResponse:
    user = current_user()
    if user is not None:
        return redirect(DASHBOARD_PATHS[user.role])
    return render_template("login.html")


@web_bp.get(DASHBOARD_PATHS[ROLE_CHEF])
@page_roles_required(ROLE_CHEF)
def chef_page() -> str:
    return render_template("chef.html", user=current_user())


@web_bp.get(DASHBOARD_PATHS[ROLE_MANAGER])
@page_roles_required(ROLE_MANAGER)
def manager_page() -> str:
    return render_template("manager.html", user=current_user())
