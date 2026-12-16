"""Authenticating a sensor request from its HTTP headers.

The Pi sends two headers:

    X-Device-ID: tray-pi-01
    Authorization: Bearer <device token>

Every failure (missing header, malformed value, unknown device, wrong token,
inactive device) produces the same generic 401, so nothing reveals which
device IDs exist.
"""

from __future__ import annotations

import logging
import re

from flask import request

from app.exceptions import ApiError
from app.repositories.device_repo import DeviceRecord
from app.security.device_tokens import DEVICE_CODE_PATTERN
from app.services import device_service

logger = logging.getLogger(__name__)

_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9._~+/=-]{20,200}")


def authenticate_request() -> DeviceRecord:
    """Return the authenticated device or raise a generic 401 ``ApiError``."""
    device_code = request.headers.get("X-Device-ID", "")
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")

    well_formed = (
        DEVICE_CODE_PATTERN.fullmatch(device_code) is not None
        and scheme.lower() == "bearer"
        and _TOKEN_PATTERN.fullmatch(token) is not None
    )
    device = device_service.authenticate_device(device_code, token) if well_formed else None

    if device is None:
        # %r escapes control characters so a crafted header cannot forge log lines.
        logger.warning(
            "Device authentication failed from %s (device %r)",
            request.remote_addr,
            device_code[:64],
        )
        raise ApiError(
            401,
            "invalid_device_credentials",
            "Invalid device credentials.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return device
