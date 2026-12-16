"""HTML pages: access, redirects, and the front-end security rules."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from helpers7 import log_in

import app as app_package

APP_DIR = Path(app_package.__file__).parent
TEMPLATES = sorted((APP_DIR / "templates").glob("*.html"))
SCRIPTS = sorted((APP_DIR / "static" / "js").glob("*.js"))
STYLES = sorted((APP_DIR / "static" / "css").glob("*.css"))
PAGES = ["/login", "/chef", "/manager"]


def code_of_template(path: Path) -> str:
    """Template text without {# Jinja comments #}, which may legitimately mention forbidden things."""
    return re.sub(r"\{#.*?#\}", "", path.read_text(encoding="utf-8"), flags=re.DOTALL)


def code_of_script(path: Path) -> str:
    """Script text without // and /* */ comments."""
    text = re.sub(r"/\*.*?\*/", "", path.read_text(encoding="utf-8"), flags=re.DOTALL)
    return re.sub(r"(?m)^\s*//.*$|(?<=\s)//\s.*$", "", text)


def location(response):
    return response.headers["Location"]


# ---- visitors who are not logged in -----------------------------------------------------------
def test_root_sends_visitors_to_the_login_page(client, backend):
    response = client.get("/")
    assert response.status_code == 302 and location(response) == "/login"


@pytest.mark.parametrize("path", ["/chef", "/manager"])
def test_dashboards_redirect_to_login_without_a_session(client, backend, path):
    response = client.get(path)
    assert response.status_code == 302 and location(response) == "/login"
    assert "Buffet" not in response.get_data(as_text=True)


def test_login_page_is_public_and_contains_the_form(client, backend):
    response = client.get("/login")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'id="login-form"' in html and 'type="password"' in html
    assert 'autocomplete="current-password"' in html


def test_login_form_never_falls_back_to_a_get_that_would_put_the_password_in_the_url(client, backend):
    html = client.get("/login").get_data(as_text=True)
    form = re.search(r"<form[^>]*id=\"login-form\"[^>]*>", html).group(0)
    assert 'method="post"' in form and 'action="/api/v1/auth/login"' in form


# ---- logged-in users -------------------------------------------------------------------------------
@pytest.mark.parametrize(("role", "own", "other"), [("chef", "/chef", "/manager"), ("manager", "/manager", "/chef")])
def test_each_role_sees_only_its_own_dashboard(client, backend, role, own, other):
    log_in(client, backend, role)
    page = client.get(own)
    assert page.status_code == 200 and f"{role}01" in page.get_data(as_text=True)
    wrong = client.get(other)
    assert wrong.status_code == 302 and location(wrong) == own
    assert client.get("/").headers["Location"] == own
    assert client.get("/login").headers["Location"] == own


def test_login_response_names_the_page_that_exists(client, backend):
    backend.make_user("chef01", "correct-horse-battery-9", "chef")
    body = client.post("/api/v1/auth/login", json={"login_id": "chef01", "password": "correct-horse-battery-9"}).get_json()
    assert body["redirect"] == "/chef" and client.get(body["redirect"]).status_code == 200


def test_after_logout_the_dashboard_is_closed_again(client, backend):
    log_in(client, backend, "chef")
    assert client.get("/chef").status_code == 200
    assert client.post("/api/v1/auth/logout").status_code == 200
    assert client.get("/chef").status_code == 302


def test_a_deactivated_account_loses_the_page_immediately(client, backend):
    user_id = log_in(client, backend, "chef")
    backend.store.rows[user_id]["is_active"] = False
    assert client.get("/chef").status_code == 302


def test_redirects_never_follow_a_value_from_the_request(client, backend):
    for url in ("/chef?next=//evil.example", "/manager?redirect=https://evil.example", "/?next=//evil.example"):
        assert client.get(url).headers["Location"] == "/login"
    log_in(client, backend, "chef")
    assert client.get("/login?next=//evil.example").headers["Location"] == "/chef"


@pytest.mark.parametrize("path", PAGES)
def test_pages_only_allow_get(client, backend, path):
    log_in(client, backend, "chef")
    assert client.post(path, json={}).status_code == 405
    assert client.delete(path).status_code == 405


@pytest.mark.parametrize("path", PAGES)
def test_pages_are_never_cached_and_carry_the_security_headers(client, backend, path):
    log_in(client, backend, "chef" if path != "/manager" else "manager")
    response = client.get(path) if path != "/login" else client.get("/login", headers={})
    target = response if response.status_code == 200 else client.get(response.headers["Location"])
    assert target.headers["Cache-Control"] == "no-store"
    csp = target.headers["Content-Security-Policy"]
    assert "script-src 'self'" in csp and "'unsafe-inline'" not in csp and "'unsafe-eval'" not in csp
    assert target.headers["X-Frame-Options"] == "DENY"


# ---- static files -------------------------------------------------------------------------------------
def test_static_files_are_public_so_the_login_page_can_load_them(client, backend):
    assert client.get("/static/js/api.js").status_code == 200
    assert client.get("/static/css/app.css").status_code == 200
    sound = client.get("/static/sounds/refill-alert.wav")
    assert sound.status_code == 200 and sound.data[:4] == b"RIFF"


@pytest.mark.parametrize("path", ["/static/../config.py", "/static/..%2fconfig.py", "/static/%2e%2e/config.py", "/static/js/"])
def test_static_route_cannot_read_source_files(client, backend, path):
    assert client.get(path).status_code == 404


# ---- front-end security rules (the UI/UX developer's pages must keep them) -------------------------------
@pytest.mark.parametrize("template", TEMPLATES, ids=lambda p: p.name)
def test_templates_have_no_inline_script_style_or_handlers(template):
    html = code_of_template(template)
    for tag in re.findall(r"<script\b[^>]*>", html):
        assert "src=" in tag, f"inline <script> in {template.name}"
    assert not re.search(r"<script\b[^>]*>\s*[^<\s]", html), "script body found"
    assert not re.search(r"\sstyle\s*=", html), "inline style attribute"
    assert not re.search(r"<style\b", html), "inline <style> element"
    assert not re.search(r"\son[a-z]+\s*=", html, re.IGNORECASE), "inline event handler"
    assert not re.search(r"javascript:", html, re.IGNORECASE)
    assert not re.search(r"(?:src|href)=[\"']?(?:https?:)?//", html), "external file (CDN)"


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_scripts_never_build_html_from_text_or_run_strings(script):
    source = code_of_script(script)
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function", "setTimeout(\"", "localStorage", "sessionStorage", "document.cookie"):
        assert forbidden not in source, f"{forbidden} in {script.name}"


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_scripts_only_call_their_own_server(script):
    source = code_of_script(script)
    assert not re.search(r"https?://", source), f"absolute URL in {script.name}"


@pytest.mark.parametrize("style", STYLES, ids=lambda p: p.name)
def test_styles_load_nothing_from_other_sites(style):
    css = style.read_text(encoding="utf-8")
    assert "@import" not in css and not re.search(r"url\(\s*[\"']?(?:https?:)?//", css)


def test_every_script_file_a_template_loads_exists(client, backend):
    for template in TEMPLATES:
        for name in re.findall(r"filename='(js/[^']+)'", template.read_text(encoding="utf-8")):
            assert (APP_DIR / "static" / name).is_file(), name
