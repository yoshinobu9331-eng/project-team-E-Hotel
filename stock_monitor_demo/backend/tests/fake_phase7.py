"""In-memory stand-in for the Phase 7 tables (dishes, refills, headcount).

It extends the Phase 6 sensor fake, so one store serves the sensor endpoint AND
the dish endpoints. Every database transaction is snapshotted and restored on
error, so atomicity (all-or-nothing) can be tested for real.

The real SQL is checked separately in tests/test_phase7_repos.py.
"""

from __future__ import annotations

import copy
from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from fake_backend import FakeSensorStore

from app.repositories import (
    customer_repo,
    device_repo,
    food_repo,
    preparation_repo,
    reservation_repo,
    waste_repo,
    weight_repo,
)
from app.repositories.customer_repo import Counts
from app.repositories.food_repo import DuplicateFoodNameError, FoodRecord, FoodView
from app.repositories.preparation_repo import PreparationRow
from app.repositories.reservation_repo import ReservationRecord

NOW = datetime(2026, 11, 29, 12, 0, 0)


class FakeStore(FakeSensorStore):
    def __init__(self, users: Any) -> None:
        super().__init__()
        self.users = users  # the FakeUserStore, for login IDs
        self.preparations: list[dict[str, Any]] = []
        self.counts = {"current": 0, "expected": 0}
        self.reservations: dict[int, dict[str, Any]] = {}
        self.events: list[dict[str, Any]] = []
        self.wastes: list[dict[str, Any]] = []
        self._next_prep = 1
        self._next_waste = 1
        self._next_reservation = 1

    # ---- test helpers ---------------------------------------------------------
    def add_food(  # type: ignore[override]
        self,
        name: str = "Fried rice",
        baseline_g: str = "4000",
        *,
        deleted: bool = False,
        low: str = "50",
        refill: str = "30",
        device_id: int | None = None,
    ) -> int:
        food_id = super().add_food(name, baseline_g, deleted=deleted)
        self.foods[food_id].update(low=low, refill=refill)
        if device_id is not None:
            self.devices[device_id]["food_id"] = food_id
        return food_id

    def add_reading(
        self, food_id: int, net_g: str, *, measured_at: datetime, received_at: datetime | None = None
    ) -> None:
        """Insert a measurement directly (with chosen timestamps)."""
        device = next(d for d in self.devices.values() if d["food_id"] == food_id)
        sequence = max((w["sequence_number"] for w in self.weights), default=0) + 1
        self.insert_weight_record(
            None,
            device_id=device["id"],
            food_id=food_id,
            sequence_number=sequence,
            gross_weight_g=Decimal(net_g) + Decimal(device["tray_tare_g"]),
            net_weight_g=Decimal(net_g),
            remaining_percent=None,
            is_heartbeat=False,
            measured_at=measured_at,
            received_at=received_at or measured_at,
        )
        device["last_seen_at"] = received_at or measured_at

    def add_preparation(self, food_id: int, *, recorded_at: datetime, record_type: str = "refill") -> None:
        self.preparations.append(
            {
                "id": self._next_prep,
                "food_id": food_id,
                "record_type": record_type,
                "amount_g": Decimal("100"),
                "weight_before_g": None,
                "baseline_weight_g": Decimal("1000"),
                "note": None,
                "recorded_by": 1,
                "recorded_at": recorded_at,
            }
        )
        self._next_prep += 1

    # ---- transactions: snapshot everything ------------------------------------
    @contextmanager
    def transaction(self):  # type: ignore[override]
        snapshot = copy.deepcopy(
            (
                self.devices,
                self.weights,
                self.foods,
                self.preparations,
                self.counts,
                self.reservations,
                self.events,
                self.wastes,
            )
        )
        try:
            yield object()
        except BaseException:
            (
                self.devices,
                self.weights,
                self.foods,
                self.preparations,
                self.counts,
                self.reservations,
                self.events,
                self.wastes,
            ) = snapshot
            raise

    # ---- food_repo ----------------------------------------------------------------
    def _view(self, food: dict[str, Any]) -> FoodView:
        device = next(
            (d for d in self.devices.values() if d["food_id"] == food["id"] and d["is_active"]),
            None,
        )
        latest = max(
            (w for w in self.weights if w["food_id"] == food["id"]),
            key=lambda w: (w["measured_at"], w["id"]),
            default=None,
        )
        return FoodView(
            id=food["id"],
            name=food["name"],
            current_baseline_g=Decimal(food["baseline"]),
            low_threshold_percent=Decimal(food["low"]),
            refill_threshold_percent=Decimal(food["refill"]),
            device_code=device["device_code"] if device else None,
            tray_tare_g=Decimal(device["tray_tare_g"]) if device else None,
            max_weight_g=Decimal(device["max_weight_g"]) if device else None,
            last_seen_at=device["last_seen_at"] if device else None,
            latest_net_weight_g=latest["net_weight_g"] if latest else None,
            latest_measured_at=latest["measured_at"] if latest else None,
            latest_received_at=latest["received_at"] if latest else None,
        )

    def list_active_views(self, connection):
        active = [f for f in self.foods.values() if not f["deleted"]]
        return [self._view(f) for f in sorted(active, key=lambda f: (f["name"], f["id"]))]

    def get_active_view(self, connection, food_id):
        food = self.foods.get(food_id)
        return self._view(food) if food and not food["deleted"] else None

    def get_active_for_update(self, connection, food_id):
        row = self.foods.get(food_id)
        if row is None or row["deleted"]:
            return None
        return FoodRecord(id=row["id"], name=row["name"], current_baseline_g=Decimal(row["baseline"]))

    def insert_food(self, connection, *, name, baseline_g, low_threshold_percent,
                    refill_threshold_percent, created_by):
        # The real table's unique key on active names is case/accent-insensitive.
        if any(not f["deleted"] and f["name"].casefold() == name.casefold() for f in self.foods.values()):
            raise DuplicateFoodNameError
        food_id = len(self.foods) + 1
        self.foods[food_id] = {
            "id": food_id,
            "name": name,
            "baseline": str(baseline_g),
            "deleted": False,
            "low": str(low_threshold_percent),
            "refill": str(refill_threshold_percent),
            "created_by": created_by,
        }
        return food_id

    def get_thresholds(self, connection, food_id):
        row = self.foods.get(food_id)
        if row is None or row["deleted"]:
            return None
        return Decimal(row.get("low", "50.00")), Decimal(row.get("refill", "30.00"))

    def update_details(self, connection, food_id, *, name, low_threshold_percent,
                       refill_threshold_percent):
        if any(
            f["id"] != food_id and not f["deleted"] and f["name"].casefold() == name.casefold()
            for f in self.foods.values()
        ):
            raise DuplicateFoodNameError
        row = self.foods[food_id]
        row["name"] = name
        row["low"] = str(low_threshold_percent)
        row["refill"] = str(refill_threshold_percent)

    def update_baseline(self, connection, food_id, baseline_g):
        self.foods[food_id]["baseline"] = str(baseline_g)

    def soft_delete(self, connection, food_id, user_id, now):
        self.foods[food_id]["deleted"] = True
        self.foods[food_id]["deleted_by"] = user_id

    # ---- device_repo additions ---------------------------------------------------
    def get_active_by_food_id(self, connection, food_id):
        for row in self.devices.values():
            if row["food_id"] == food_id and row["is_active"]:
                return self.get_by_code(connection, row["device_code"])
        return None

    def assign_food(self, connection, device_id, food_id):
        row = self.devices[device_id]
        if row["is_active"] and row["food_id"] is None:
            row["food_id"] = food_id
            return True
        return False

    def clear_food(self, connection, food_id):
        for row in self.devices.values():
            if row["food_id"] == food_id:
                row["food_id"] = None

    # ---- waste_repo -----------------------------------------------------------------
    def insert_waste(self, connection, **fields):
        record = dict(fields, id=self._next_waste)
        self._next_waste += 1
        self.wastes.append(record)
        return record["id"]

    # ---- preparation_repo ---------------------------------------------------------
    def insert_record(self, connection, **fields):
        record = dict(fields, id=self._next_prep)
        self._next_prep += 1
        self.preparations.append(record)
        return record["id"]

    def get_last_recorded_at(self, connection, food_id):
        times = [p["recorded_at"] for p in self.preparations if p["food_id"] == food_id]
        return max(times) if times else None

    def list_for_food(self, connection, food_id, limit, offset):
        rows = sorted(
            (p for p in self.preparations if p["food_id"] == food_id),
            key=lambda p: (p["recorded_at"], p["id"]),
            reverse=True,
        )
        return [
            PreparationRow(
                id=p["id"],
                record_type=p["record_type"],
                amount_g=p["amount_g"],
                weight_before_g=p["weight_before_g"],
                baseline_weight_g=p["baseline_weight_g"],
                note=p["note"],
                recorded_by=self.users.rows[p["recorded_by"]]["login_id"],
                recorded_at=p["recorded_at"],
            )
            for p in rows[offset : offset + limit]
        ]

    # ---- weight_repo additions ----------------------------------------------------
    def get_latest_for_food(self, connection, food_id):
        rows = [w for w in self.weights if w["food_id"] == food_id and w["net_weight_g"] is not None]
        if not rows:
            return None
        newest = max(rows, key=lambda w: (w["measured_at"], w["id"]))
        return weight_repo.LatestReading(
            net_weight_g=newest["net_weight_g"], received_at=newest["received_at"]
        )

    def get_min_net_since(self, connection, food_id, since):
        values = [
            w["net_weight_g"]
            for w in self.weights
            if w["food_id"] == food_id and w["measured_at"] >= since and w["net_weight_g"] is not None
        ]
        return min(values) if values else None

    # ---- customer_repo ------------------------------------------------------------
    def get_counts(self, connection):
        return Counts(self.counts["current"], self.counts["expected"], None)

    get_counts_for_update = get_counts

    def set_counts(self, connection, current_count, expected_count):
        self.counts = {"current": current_count, "expected": expected_count}

    def insert_event(self, connection, **fields):
        self.events.append(dict(fields, id=len(self.events) + 1))
        return len(self.events)

    # ---- reservation_repo ---------------------------------------------------------
    def create(self, connection, *, party_size, reference_label, reservation_time, created_by):
        reservation_id = self._next_reservation
        self._next_reservation += 1
        self.reservations[reservation_id] = {
            "id": reservation_id,
            "party_size": party_size,
            "reference_label": reference_label,
            "reservation_time": reservation_time,
            "status": "confirmed",
        }
        return reservation_id

    def get_for_update(self, connection, reservation_id):
        row = self.reservations.get(reservation_id)
        return ReservationRecord(**row) if row else None

    def set_status(self, connection, reservation_id, status):
        self.reservations[reservation_id]["status"] = status

    def list_confirmed(self, connection, limit):
        rows = [r for r in self.reservations.values() if r["status"] == "confirmed"]
        rows.sort(key=lambda r: (r["reservation_time"] is None, r["reservation_time"] or NOW, r["id"]))
        return [ReservationRecord(**r) for r in rows[:limit]]


def install(monkeypatch, store: FakeStore) -> None:
    """Point every repository function at the fake store."""
    from app.repositories import db

    monkeypatch.setattr(waste_repo, "insert_record", store.insert_waste)
    for module, names in (
        (device_repo, ("get_by_code", "claim_sequence", "create_device", "replace_token",
                       "get_active_by_food_id", "assign_food", "clear_food")),
        (food_repo, ("get_active_by_id", "list_active_views", "get_active_view",
                     "get_active_for_update", "insert_food", "update_baseline", "soft_delete",
                     "get_thresholds", "update_details")),
        (weight_repo, ("insert_weight_record", "get_latest_for_food", "get_min_net_since")),
        (preparation_repo, ("insert_record", "get_last_recorded_at", "list_for_food")),
        (customer_repo, ("get_counts", "get_counts_for_update", "set_counts", "insert_event")),
        (reservation_repo, ("create", "get_for_update", "set_status", "list_confirmed")),
    ):
        for name in names:
            monkeypatch.setattr(module, name, getattr(store, name))
    monkeypatch.setattr(db, "transaction", store.transaction)
    monkeypatch.setattr(db, "get_connection", store.transaction)
