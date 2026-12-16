"""The create_admin command-line script."""

from __future__ import annotations

from scripts import create_admin

from app.exceptions import DatabaseUnavailableError

PASSWORD = "correct-horse-battery-9"


def run(app, monkeypatch, passwords, argv=("--login-id", "manager01")):
    answers = iter(passwords)
    monkeypatch.setattr("getpass.getpass", lambda prompt="": next(answers))
    return create_admin.main(list(argv), app_factory=lambda: app)


def test_creates_a_manager_by_default(app, backend, monkeypatch, capsys):
    assert run(app, monkeypatch, [PASSWORD, PASSWORD]) == 0
    row = next(iter(backend.store.rows.values()))
    assert row["login_id"] == "manager01"
    assert row["role"] == "manager"
    assert row["password_hash"].startswith("$argon2id$")
    out = capsys.readouterr().out
    assert "Created manager account 'manager01'" in out
    assert PASSWORD not in out


def test_can_create_a_chef(app, backend, monkeypatch):
    argv = ("--login-id", "chef01", "--role", "chef")
    assert run(app, monkeypatch, [PASSWORD, PASSWORD], argv) == 0
    assert next(iter(backend.store.rows.values()))["role"] == "chef"


def test_mismatched_passwords_create_nothing(app, backend, monkeypatch, capsys):
    assert run(app, monkeypatch, [PASSWORD, "something-else-entirely"]) == 1
    assert backend.store.rows == {}
    assert "do not match" in capsys.readouterr().out


def test_weak_password_is_refused_with_a_reason(app, backend, monkeypatch, capsys):
    assert run(app, monkeypatch, ["short", "short"]) == 1
    assert backend.store.rows == {}
    assert "password" in capsys.readouterr().out


def test_database_outage_gives_a_clear_message(app, backend, monkeypatch, capsys):
    def down(*args, **kwargs):
        raise DatabaseUnavailableError("down")

    monkeypatch.setattr("app.services.user_service.create_user", down)
    assert run(app, monkeypatch, [PASSWORD, PASSWORD]) == 2
    assert "cannot use the database" in capsys.readouterr().out


def test_unknown_role_is_rejected_by_the_argument_parser(app, backend, monkeypatch):
    import pytest

    with pytest.raises(SystemExit):
        run(app, monkeypatch, [PASSWORD, PASSWORD], ("--login-id", "x1x", "--role", "admin"))
