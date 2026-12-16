"""In-memory stand-ins for the database layer, so tests need no MySQL.

The real SQL is checked separately (tests/test_user_repo.py). Everything else,
including lockout, sessions and access control, runs against these fakes.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache
from typing import Any

from app.repositories import user_repo
from app.repositories.user_repo import UserRecord
from app.security import passwords


@lru_cache(maxsize=None)
def hash_for(password: str) -> str:
    """Hash once per distinct password; hashing is deliberately slow."""
    return passwords.hash_password(password)


class FakeUserStore:
    """Mimics app.repositories.user_repo."""

    def __init__(self) -> None:
        self.rows: dict[int, dict[str, Any]] = {}
        self._next_id = 1
        self.lookups_by_login_id = 0
        self.lookups_by_id = 0

    def add_user(
        self,
        login_id: str,
        password_hash: str,
        role: str = "chef",
        *,
        is_active: bool = True,
        failed_login_count: int = 0,
        locked_until: datetime | None = None,
    ) -> int:
        user_id = self._next_id
        self._next_id += 1
        self.rows[user_id] = {
            "id": user_id,
            "login_id": login_id,
            "password_hash": password_hash,
            "role": role,
            "is_active": is_active,
            "failed_login_count": failed_login_count,
            "locked_until": locked_until,
            "last_login_at": None,
        }
        return user_id

    @staticmethod
    def _record(row: dict[str, Any]) -> UserRecord:
        return UserRecord(
            id=row["id"],
            login_id=row["login_id"],
            password_hash=row["password_hash"],
            role=row["role"],
            is_active=row["is_active"],
            failed_login_count=row["failed_login_count"],
            locked_until=row["locked_until"],
        )

    # ---- the user_repo interface -------------------------------------------------
    def get_by_login_id_for_update(self, connection, login_id):
        self.lookups_by_login_id += 1
        for row in self.rows.values():
            if row["login_id"].lower() == login_id.lower():
                return self._record(row)
        return None

    def get_by_id(self, connection, user_id):
        self.lookups_by_id += 1
        row = self.rows.get(user_id)
        return self._record(row) if row else None

    def record_login_success(self, connection, user_id, now, new_password_hash=None):
        row = self.rows[user_id]
        row["failed_login_count"] = 0
        row["locked_until"] = None
        row["last_login_at"] = now
        if new_password_hash is not None:
            row["password_hash"] = new_password_hash

    def record_login_failure(self, connection, user_id, failed_login_count, locked_until):
        row = self.rows[user_id]
        row["failed_login_count"] = failed_login_count
        row["locked_until"] = locked_until

    def create_user(self, connection, login_id, password_hash, role):
        if any(r["login_id"].lower() == login_id.lower() for r in self.rows.values()):
            raise user_repo.DuplicateLoginIdError
        return self.add_user(login_id, password_hash, role)


class FakeAuditLog:
    """Collects audit entries instead of inserting them."""

    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []

    def insert_audit_log(self, connection, **fields) -> None:
        self.entries.append(fields)

    def actions(self) -> list[str]:
        return [entry["action"] for entry in self.entries]


class FakeClock:
    """A controllable replacement for app.timeutil.utcnow."""

    def __init__(self) -> None:
        self.now = datetime(2026, 11, 29, 12, 0, 0)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, *, minutes: int) -> None:
        self.now += timedelta(minutes=minutes)


@dataclass
class Backend:
    store: FakeUserStore
    audit: FakeAuditLog
    clock: FakeClock

    def make_user(self, login_id: str, password: str, role: str = "chef", **kwargs) -> int:
        return self.store.add_user(login_id, hash_for(password), role, **kwargs)


@contextmanager
def fake_transaction():
    yield object()


# ---------------------------------------------------------------------------------
# Sensor path fakes (Phase 6)
# ---------------------------------------------------------------------------------
import copy  # noqa: E402
from decimal import Decimal  # noqa: E402

from app.repositories import weight_repo  # noqa: E402
from app.repositories.device_repo import DeviceRecord  # noqa: E402
from app.repositories.food_repo import FoodRecord  # noqa: E402
from app.security import device_tokens  # noqa: E402


class FakeSensorStore:
    """In-memory devices, foods and weight records, with real rollback behaviour."""

    def __init__(self) -> None:
        self.devices: dict[int, dict[str, Any]] = {}
        self.foods: dict[int, dict[str, Any]] = {}
        self.weights: list[dict[str, Any]] = []
        self.audit_fail_once = False
        self._next_device = 1
        self._next_weight = 1

    # ---- test helpers --------------------------------------------------------
    def add_device(
        self,
        code: str = "tray-pi-01",
        token: str = "t" * 43,
        *,
        max_weight_g: str = "20000",
        tray_tare_g: str = "500",
        food_id: int | None = None,
        is_active: bool = True,
        last_sequence: int = 0,
    ) -> int:
        device_id = self._next_device
        self._next_device += 1
        self.devices[device_id] = {
            "id": device_id,
            "device_code": code,
            "token_hash": device_tokens.hash_token(token),
            "tray_tare_g": tray_tare_g,
            "max_weight_g": max_weight_g,
            "food_id": food_id,
            "is_active": is_active,
            "last_sequence": last_sequence,
            "last_seen_at": None,
        }
        return device_id

    def add_food(self, name: str = "Fried rice", baseline_g: str = "4000", *, deleted: bool = False) -> int:
        food_id = len(self.foods) + 1
        self.foods[food_id] = {"id": food_id, "name": name, "baseline": baseline_g, "deleted": deleted}
        return food_id

    # ---- transactions --------------------------------------------------------
    @contextmanager
    def transaction(self):
        snapshot = (copy.deepcopy(self.devices), copy.deepcopy(self.weights))
        try:
            yield object()
        except BaseException:
            self.devices, self.weights = snapshot
            raise

    # ---- device_repo interface ----------------------------------------------
    def get_by_code(self, connection, device_code):
        for row in self.devices.values():
            if row["device_code"] == device_code:
                return DeviceRecord(
                    id=row["id"],
                    device_code=row["device_code"],
                    token_hash=row["token_hash"],
                    tray_tare_g=Decimal(row["tray_tare_g"]),
                    max_weight_g=Decimal(row["max_weight_g"]),
                    food_id=row["food_id"],
                    is_active=row["is_active"],
                    last_sequence=row["last_sequence"],
                )
        return None

    def claim_sequence(self, connection, device_id, sequence, now):
        row = self.devices[device_id]
        if row["is_active"] and row["last_sequence"] < sequence:
            row["last_sequence"] = sequence
            row["last_seen_at"] = now
            return True
        return False

    def create_device(self, connection, device_code, token_hash, max_weight_g, tray_tare_g):
        from app.repositories import device_repo

        if any(r["device_code"] == device_code for r in self.devices.values()):
            raise device_repo.DuplicateDeviceError
        device_id = self.add_device(
            device_code, max_weight_g=str(max_weight_g), tray_tare_g=str(tray_tare_g)
        )
        self.devices[device_id]["token_hash"] = token_hash
        return device_id

    def replace_token(self, connection, device_code, token_hash):
        for row in self.devices.values():
            if row["device_code"] == device_code:
                row["token_hash"] = token_hash
                row["last_sequence"] = 0
                return True
        return False

    # ---- food_repo / weight_repo interfaces ----------------------------------
    def get_active_by_id(self, connection, food_id):
        row = self.foods.get(food_id)
        if row is None or row["deleted"]:
            return None
        return FoodRecord(id=row["id"], name=row["name"], current_baseline_g=Decimal(row["baseline"]))

    def insert_weight_record(self, connection, **fields):
        if any(
            w["device_id"] == fields["device_id"] and w["sequence_number"] == fields["sequence_number"]
            for w in self.weights
        ):
            raise weight_repo.DuplicateSequenceError
        record = dict(fields, id=self._next_weight)
        self._next_weight += 1
        self.weights.append(record)
        return record["id"]
