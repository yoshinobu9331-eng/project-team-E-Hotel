"""Register a Raspberry Pi, or issue it a new token.

Run from the ``backend/`` folder with the virtual environment active:

    python -m scripts.register_device create --device-code tray-pi-01 --max-weight-g 20000
    python -m scripts.register_device rotate-token --device-code tray-pi-01

--max-weight-g is REQUIRED and has no default. Use the rated capacity printed on
the load cell (or lower). The server rejects any reading above it.

The web app's database account cannot create devices or change tokens (by
design). Set PROVISION_DB_USER to a temporary account created from
migrations/003_provisioning_user_grants.sql; the script then asks for its
password at a hidden prompt:

    PowerShell:   $env:PROVISION_DB_USER = "buffet_provision"
    macOS/Linux:  export PROVISION_DB_USER=buffet_provision

The token is printed ONCE. Copy it into the Pi's configuration immediately; the
server keeps only a hash and can never show it again.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from flask import Flask

from app import create_app
from app.config import ConfigError
from app.exceptions import ApiError, DatabaseUnavailableError
from app.services import device_service


def _default_factory(overrides: Mapping[str, Any] | None) -> Flask:
    return create_app(None, overrides)


def main(
    argv: Sequence[str] | None = None,
    app_factory: Callable[[Mapping[str, Any] | None], Flask] = _default_factory,
) -> int:
    """Return 0 on success, non-zero on failure."""
    parser = argparse.ArgumentParser(description="Register a Raspberry Pi or re-key it.")
    commands = parser.add_subparsers(dest="command", required=True)

    create = commands.add_parser("create", help="register a new device")
    create.add_argument("--device-code", required=True, help="for example tray-pi-01")
    create.add_argument(
        "--max-weight-g",
        required=True,
        help="highest gross weight (tray + food) in grams; from the load cell's rating",
    )
    create.add_argument("--tray-tare-g", default="0", help="empty tray weight in grams")

    rotate = commands.add_parser("rotate-token", help="issue a new token")
    rotate.add_argument("--device-code", required=True)

    args = parser.parse_args(argv)

    overrides: dict[str, Any] = {}
    provision_user = os.environ.get("PROVISION_DB_USER")
    if provision_user:
        overrides["DB_USER"] = provision_user
        overrides["DB_PASSWORD"] = getpass.getpass(
            f"Password for database user '{provision_user}': "
        )

    try:
        app = app_factory(overrides or None)
        with app.app_context():
            if args.command == "create":
                device = device_service.create_device(
                    args.device_code,
                    args.max_weight_g,
                    args.tray_tare_g,
                    client_ip="cli",
                )
            else:
                device = device_service.rotate_token(args.device_code, client_ip="cli")
    except ApiError as exc:
        print(f"Error: {exc.message}")
        for field, message in ((exc.details or {}).get("fields") or {}).items():
            print(f"  - {field}: {message}")
        return 1
    except DatabaseUnavailableError:
        print(
            "Error: cannot use the database. Check the DB_* settings, and that the "
            "account has the grants from migrations/003_provisioning_user_grants.sql."
        )
        return 2
    except ConfigError as exc:
        print(f"Configuration error: {exc}")
        return 3

    print(f"Device '{device.device_code}' (id {device.id}) is ready.")
    print()
    print("Device token (shown only once; copy it to the Pi now):")
    print(f"  {device.token}")
    print()
    print("On the Pi, keep it in a private file (for example .env) and never commit it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
