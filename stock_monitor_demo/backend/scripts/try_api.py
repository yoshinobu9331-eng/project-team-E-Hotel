"""Call the API as a logged-in person, for manual testing (standard library only).

Logs in, fetches the CSRF token, sends ONE request and prints the status and body.
The password is read from the environment variable BUFFET_PASSWORD, or asked for
without echo. It is never taken from the command line.

Examples:
    python -m scripts.try_api --login-id chef01 GET /api/v1/foods
    python -m scripts.try_api --login-id chef01 POST /api/v1/foods \
        --json '{"name": "Fried rice", "baseline_weight_g": 4000}'
"""

from __future__ import annotations

import argparse
import getpass
import http.cookiejar
import json
import os
import sys
import urllib.error
import urllib.request


def _send(opener, base, method, path, body=None, token=None):
    headers = {"Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["X-CSRFToken"] = token
    request = urllib.request.Request(base + path, data=data, method=method, headers=headers)
    try:
        with opener.open(request, timeout=15) as response:
            return response.status, json.loads(response.read() or b"null")
    except urllib.error.HTTPError as error:
        raw = error.read()
        try:
            return error.code, json.loads(raw)
        except ValueError:
            return error.code, raw.decode("utf-8", "replace")[:300]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("method", choices=["GET", "POST", "DELETE"])
    parser.add_argument("path", help="for example /api/v1/foods")
    parser.add_argument("--url", default="http://127.0.0.1:5000")
    parser.add_argument("--login-id", required=True)
    parser.add_argument("--json", dest="body", help="JSON request body")
    args = parser.parse_args()

    if not args.path.startswith("/api/"):
        parser.error("path must start with /api/")
    body = None
    if args.body is not None:
        try:
            body = json.loads(args.body)
        except ValueError:
            parser.error("--json is not valid JSON")
    password = os.environ.get("BUFFET_PASSWORD") or getpass.getpass("Password: ")

    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    status, data = _send(opener, args.url, "GET", "/api/v1/auth/csrf")
    if status != 200:
        print(f"Cannot get CSRF token: {status} {data}")
        return 1
    status, data = _send(
        opener, args.url, "POST", "/api/v1/auth/login",
        {"login_id": args.login_id, "password": password}, data["csrf_token"],
    )
    if status != 200:
        print(f"Login failed: {status} {data}")
        return 1
    token = data.get("csrf_token")
    status, data = _send(opener, args.url, args.method, args.path, body, token)
    print(status)
    print(json.dumps(data, indent=2, ensure_ascii=False) if not isinstance(data, str) else data)
    return 0 if status < 400 else 2


if __name__ == "__main__":
    sys.exit(main())
