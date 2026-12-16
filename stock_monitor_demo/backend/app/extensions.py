"""Shared Flask extension instances.

They are created here without an app and bound in ``create_app`` so that other
modules can import them (for example ``@limiter.limit(...)`` on a view).

* ``csrf``: protects every state-changing request that uses the session
  cookie. The sensor endpoint authenticates with a device token instead of a
  cookie, so it is exempted explicitly in Phase 6 (``csrf.exempt``).
* ``limiter``: per-client-IP rate limiting. The default limit comes from
  ``RATELIMIT_DEFAULT``; sensitive endpoints such as login get stricter
  limits in Phase 5. The in-memory storage is per process, so run Gunicorn
  with ONE worker process and several threads (see the deployment files).
"""

from __future__ import annotations

from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_wtf.csrf import CSRFProtect

csrf = CSRFProtect()
limiter = Limiter(key_func=get_remote_address)
