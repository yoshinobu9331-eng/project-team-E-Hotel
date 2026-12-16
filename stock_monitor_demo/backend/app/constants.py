"""Constants shared across layers."""

from __future__ import annotations

ROLE_CHEF = "chef"
ROLE_MANAGER = "manager"
ROLES = frozenset({ROLE_CHEF, ROLE_MANAGER})

# Where each role lands after login, and where visitors who are not logged in go.
# These are fixed server-side values: a redirect target is never read from a request.
DASHBOARD_PATHS = {ROLE_CHEF: "/chef", ROLE_MANAGER: "/manager"}
LOGIN_PATH = "/login"
