"""Create a staff account from the command line.

Use it once to create the first manager. Run it from the ``backend/`` folder
with the virtual environment active:

    python -m scripts.create_admin
    python -m scripts.create_admin --login-id manager01 --role manager

The password is always typed at a hidden prompt and never passed as an
argument, because command-line arguments end up in the shell history.
"""

from __future__ import annotations

import argparse
import getpass
import sys
from collections.abc import Callable, Sequence

from flask import Flask

from app import create_app
from app.config import ConfigError
from app.constants import ROLE_MANAGER, ROLES
from app.exceptions import ApiError, DatabaseUnavailableError
from app.services import user_service


def main(
    argv: Sequence[str] | None = None,
    app_factory: Callable[[], Flask] = create_app,
) -> int:
    """Return 0 on success, non-zero on failure."""
    parser = argparse.ArgumentParser(description="Create a chef or manager account.")
    parser.add_argument("--login-id", help="ID the person will log in with")
    parser.add_argument("--role", choices=sorted(ROLES), default=ROLE_MANAGER)
    args = parser.parse_args(argv)

    login_id = (args.login_id or input("Login ID: ")).strip()
    password = getpass.getpass("Password: ")
    if password != getpass.getpass("Repeat password: "):
        print("Error: the two passwords do not match.")
        return 1

    try:
        app = app_factory()
        with app.app_context():
            user_id = user_service.create_user(
                login_id,
                password,
                args.role,
                created_by_user_id=None,
                client_ip="cli",
            )
    except ApiError as exc:
        print(f"Error: {exc.message}")
        for field, message in ((exc.details or {}).get("fields") or {}).items():
            print(f"  - {field}: {message}")
        return 1
    except DatabaseUnavailableError:
        print("Error: cannot use the database. Check the DB_* settings and that it is running.")
        return 2
    except ConfigError as exc:
        print(f"Configuration error: {exc}")
        return 3

    print(f"Created {args.role} account '{login_id}' (id {user_id}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
