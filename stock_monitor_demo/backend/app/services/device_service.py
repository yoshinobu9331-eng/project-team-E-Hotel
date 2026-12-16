"""Devices: authenticating a Pi, and registering or re-keying one."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from app.exceptions import ApiError
from app.repositories import db, device_repo
from app.repositories.device_repo import DeviceRecord
from app.schemas.common import validation_error
from app.security import device_tokens
from app.services import audit_service

_CENT = Decimal("0.01")
_HARD_MAX_G = Decimal("100000")


@dataclass(frozen=True)
class ProvisionedDevice:
    """Returned once when a token is issued. The token is not stored anywhere."""

    id: int
    device_code: str
    token: str


def authenticate_device(device_code: str, token: str) -> DeviceRecord | None:
    """Return the device when the token matches and the device is active, else None."""
    with db.get_connection() as connection:
        device = device_repo.get_by_code(connection, device_code)

    # Always compare, even for an unknown device, so timing reveals nothing.
    stored_hash = device.token_hash if device else device_tokens.DUMMY_HASH
    token_ok = device_tokens.tokens_match(stored_hash, token)
    if device is None or not token_ok or not device.is_active:
        return None
    return device


def _parse_grams(
    value: object, field: str, errors: dict[str, str], *, allow_zero: bool
) -> Decimal | None:
    try:
        parsed = Decimal(str(value).strip())
    except InvalidOperation:
        errors[field] = "Must be a number of grams."
        return None
    # Check finiteness first: ordering comparisons with NaN raise InvalidOperation.
    if not parsed.is_finite():
        errors[field] = "Must be a number of grams within the allowed range (maximum 100000)."
        return None
    lowest_ok = parsed >= 0 if allow_zero else parsed > 0
    if not lowest_ok or parsed > _HARD_MAX_G:
        errors[field] = "Must be a number of grams within the allowed range (maximum 100000)."
        return None
    return parsed.quantize(_CENT, ROUND_HALF_UP)


def create_device(
    device_code: str,
    max_weight_g: object,
    tray_tare_g: object = "0",
    *,
    client_ip: str | None,
) -> ProvisionedDevice:
    """Register a Pi and issue its token (shown once, never stored).

    ``max_weight_g`` has no default on purpose: it must be chosen from the load
    cell's rated capacity.

    Raises:
        ApiError: 400 for invalid input, 409 when the device code exists.
    """
    errors: dict[str, str] = {}
    code = device_code.strip() if isinstance(device_code, str) else ""
    if not device_tokens.DEVICE_CODE_PATTERN.fullmatch(code):
        errors["device_code"] = "Use 3 to 64 letters, digits, dots, underscores or hyphens."
    maximum = _parse_grams(max_weight_g, "max_weight_g", errors, allow_zero=False)
    tare = _parse_grams(tray_tare_g, "tray_tare_g", errors, allow_zero=True)
    if maximum is not None and tare is not None and tare >= maximum:
        errors["tray_tare_g"] = "Must be lower than the maximum weight."
    if errors or maximum is None or tare is None:
        raise validation_error(errors)

    token = device_tokens.generate_token()
    try:
        with db.transaction() as connection:
            device_id = device_repo.create_device(
                connection, code, device_tokens.hash_token(token), maximum, tare
            )
            audit_service.record(
                connection,
                "device_created",
                entity_type="device",
                entity_id=device_id,
                details={"max_weight_g": str(maximum)},
                ip_address=client_ip,
            )
    except device_repo.DuplicateDeviceError:
        raise ApiError(409, "device_exists", "A device with that code already exists.") from None
    return ProvisionedDevice(id=device_id, device_code=code, token=token)


def rotate_token(device_code: str, *, client_ip: str | None) -> ProvisionedDevice:
    """Issue a new token for an existing device. The old token stops working.

    Raises:
        ApiError: 404 when the device does not exist.
    """
    code = device_code.strip() if isinstance(device_code, str) else ""
    token = device_tokens.generate_token()
    with db.transaction() as connection:
        device = device_repo.get_by_code(connection, code)
        if device is None or not device_repo.replace_token(
            connection, code, device_tokens.hash_token(token)
        ):
            raise ApiError(404, "device_not_found", "No device with that code.")
        audit_service.record(
            connection,
            "device_token_rotated",
            entity_type="device",
            entity_id=device.id,
            ip_address=client_ip,
        )
    return ProvisionedDevice(id=device.id, device_code=device.device_code, token=token)
