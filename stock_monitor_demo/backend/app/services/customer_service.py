"""Customer headcount: who is in the restaurant now and who is expected.

Rules (each change is ONE transaction that also writes a ledger row):

  walk-in arrives        current  +n
  customer checks out    current  -n
  reservation confirmed  expected +n
  reservation cancelled  expected -n
  reservation checks in  expected -n  AND  current +n

The live counts row is locked before every change, so two staff members acting
at the same moment cannot corrupt the numbers. Locks are always taken in the
same order (counts first, then the reservation), which rules out deadlocks.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app import timeutil
from app.exceptions import ApiError
from app.repositories import customer_repo, db, reservation_repo
from app.repositories.customer_repo import Counts
from app.repositories.reservation_repo import ReservationRecord
from app.schemas.customer_schema import NewReservation

MAX_COUNT = 100_000
_OVERVIEW_RESERVATION_LIMIT = 200


@dataclass(frozen=True)
class Overview:
    counts: Counts
    reservations: list[ReservationRecord]


def _apply_change(
    connection: Any,
    counts: Counts,
    *,
    event_type: str,
    party_size: int,
    reservation_id: int | None,
    user_id: int,
    current_delta: int,
    expected_delta: int,
    now: datetime,
) -> Counts:
    """Check the new numbers, store them, and append the ledger row."""
    new_current = counts.current_count + current_delta
    new_expected = counts.expected_count + expected_delta
    if new_current < 0:
        raise ApiError(
            409,
            "count_below_zero",
            "That is more customers than are currently in the restaurant.",
        )
    if new_expected < 0:
        raise ApiError(
            409, "count_below_zero", "That is more customers than are currently expected."
        )
    if new_current > MAX_COUNT or new_expected > MAX_COUNT:
        raise ApiError(409, "count_too_large", "The customer count would become too large.")

    customer_repo.set_counts(connection, new_current, new_expected)
    customer_repo.insert_event(
        connection,
        event_type=event_type,
        party_size=party_size,
        reservation_id=reservation_id,
        current_after=new_current,
        expected_after=new_expected,
        created_by=user_id,
        created_at=now,
    )
    return Counts(new_current, new_expected, now)


def get_overview() -> Overview:
    """Live counts and the reservations still waiting to arrive."""
    with db.get_connection() as connection:
        counts = customer_repo.get_counts(connection)
        reservations = reservation_repo.list_confirmed(connection, _OVERVIEW_RESERVATION_LIMIT)
    return Overview(counts=counts, reservations=reservations)


def record_walk_in(party_size: int, *, user_id: int) -> Counts:
    """A group arrives without a reservation."""
    now = timeutil.utcnow()
    with db.transaction() as connection:
        counts = customer_repo.get_counts_for_update(connection)
        return _apply_change(
            connection,
            counts,
            event_type="walk_in_arrival",
            party_size=party_size,
            reservation_id=None,
            user_id=user_id,
            current_delta=party_size,
            expected_delta=0,
            now=now,
        )


def record_checkout(party_size: int, *, user_id: int) -> Counts:
    """A group leaves.

    Raises:
        ApiError: 409 if more people leave than are in the restaurant.
    """
    now = timeutil.utcnow()
    with db.transaction() as connection:
        counts = customer_repo.get_counts_for_update(connection)
        return _apply_change(
            connection,
            counts,
            event_type="checkout",
            party_size=party_size,
            reservation_id=None,
            user_id=user_id,
            current_delta=-party_size,
            expected_delta=0,
            now=now,
        )


def create_reservation(
    new: NewReservation, *, user_id: int
) -> tuple[ReservationRecord, Counts]:
    """Confirm a reservation: the expected count goes up."""
    now = timeutil.utcnow()
    with db.transaction() as connection:
        counts = customer_repo.get_counts_for_update(connection)
        reservation_id = reservation_repo.create(
            connection,
            party_size=new.party_size,
            reference_label=new.reference_label,
            reservation_time=new.reservation_time,
            created_by=user_id,
        )
        new_counts = _apply_change(
            connection,
            counts,
            event_type="reservation_confirmed",
            party_size=new.party_size,
            reservation_id=reservation_id,
            user_id=user_id,
            current_delta=0,
            expected_delta=new.party_size,
            now=now,
        )
    reservation = ReservationRecord(
        id=reservation_id,
        party_size=new.party_size,
        reference_label=new.reference_label,
        reservation_time=new.reservation_time,
        status="confirmed",
    )
    return reservation, new_counts


def _lock_confirmed(connection: Any, reservation_id: int) -> ReservationRecord:
    reservation = reservation_repo.get_for_update(connection, reservation_id)
    if reservation is None:
        raise ApiError(404, "reservation_not_found", "The reservation was not found.")
    if reservation.status != "confirmed":
        raise ApiError(
            409,
            "reservation_not_confirmed",
            "This reservation was already cancelled or checked in.",
        )
    return reservation


def cancel_reservation(reservation_id: int, *, user_id: int) -> Counts:
    """Cancel a confirmed reservation: it leaves the expected count.

    Raises:
        ApiError: 404 unknown reservation; 409 already cancelled or checked in.
    """
    now = timeutil.utcnow()
    with db.transaction() as connection:
        counts = customer_repo.get_counts_for_update(connection)
        reservation = _lock_confirmed(connection, reservation_id)
        reservation_repo.set_status(connection, reservation_id, "cancelled")
        return _apply_change(
            connection,
            counts,
            event_type="reservation_cancelled",
            party_size=reservation.party_size,
            reservation_id=reservation_id,
            user_id=user_id,
            current_delta=0,
            expected_delta=-reservation.party_size,
            now=now,
        )


def check_in_reservation(reservation_id: int, *, user_id: int) -> Counts:
    """A reserved group arrives: expected goes down and current goes up, together.

    Raises:
        ApiError: 404 unknown reservation; 409 already cancelled or checked in.
    """
    now = timeutil.utcnow()
    with db.transaction() as connection:
        counts = customer_repo.get_counts_for_update(connection)
        reservation = _lock_confirmed(connection, reservation_id)
        reservation_repo.set_status(connection, reservation_id, "checked_in")
        return _apply_change(
            connection,
            counts,
            event_type="reservation_check_in",
            party_size=reservation.party_size,
            reservation_id=reservation_id,
            user_id=user_id,
            current_delta=reservation.party_size,
            expected_delta=-reservation.party_size,
            now=now,
        )
