"""Pretend to be the Raspberry Pi, so the sensor API can be tried without hardware.

Run from the ``backend/`` folder with the virtual environment active. The server
must be running, the device must be registered, and the token must be in the
environment (never on the command line, where it would end up in shell history):

    PowerShell:   $env:DEVICE_TOKEN = "<token>"
    macOS/Linux:  export DEVICE_TOKEN=<token>

    python -m scripts.simulate_pi --url http://127.0.0.1:5000 --device-id tray-pi-01 --weights 5200 5150 5100

Each weight is sent as one reading, with a rising sequence number. Sequence
numbers start from the current Unix time, so a new run always continues above
the previous one.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from datetime import datetime, timezone


def build_payload(
    sequence: int, weight_g: float, *, heartbeat: bool = False, now: datetime | None = None
) -> dict[str, object]:
    """The JSON body for one reading."""
    moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return {
        "sequence": sequence,
        "measured_at": moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z",
        "gross_weight_g": weight_g,
        "heartbeat": heartbeat,
    }


def post_reading(
    url: str, device_id: str, token: str, payload: dict[str, object], timeout: float = 10.0
) -> tuple[int, str]:
    """POST one reading. Returns (HTTP status, response body)."""
    request = urllib.request.Request(
        url.rstrip("/") + "/api/v1/sensor/weight",
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Device-ID": device_id,
            "Authorization": f"Bearer {token}",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace")
    except urllib.error.URLError as error:
        return 0, f"cannot reach the server: {error.reason}"


def main(
    argv: Sequence[str] | None = None,
    sender: Callable[..., tuple[int, str]] = post_reading,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    parser = argparse.ArgumentParser(description="Send simulated Raspberry Pi readings.")
    parser.add_argument("--url", required=True, help="for example http://127.0.0.1:5000")
    parser.add_argument("--device-id", required=True)
    parser.add_argument("--weights", required=True, nargs="+", type=float, help="grams, tray + food")
    parser.add_argument("--interval", type=float, default=1.0, help="seconds between readings")
    parser.add_argument("--start-sequence", type=int, default=None)
    parser.add_argument("--heartbeat", action="store_true", help="mark the readings as heartbeats")
    args = parser.parse_args(argv)

    token = os.environ.get("DEVICE_TOKEN", "")
    if not token:
        print("Error: set the DEVICE_TOKEN environment variable first.")
        return 1

    sequence = args.start_sequence if args.start_sequence is not None else int(time.time())
    failures = 0
    for index, weight in enumerate(args.weights):
        payload = build_payload(sequence, weight, heartbeat=args.heartbeat)
        status, body = sender(args.url, args.device_id, token, payload)
        print(f"sequence {sequence}, {weight} g -> HTTP {status} {body.strip()}")
        if not 200 <= status < 300:
            failures += 1
        sequence += 1
        if index < len(args.weights) - 1:
            sleep(args.interval)
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
