from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg import errors

from ..db import transaction
from ..queries import RESERVATION_SELECT
from ..schemas import ReservationIn
from ..security import current_user

router = APIRouter(prefix="/reservations", tags=["reservations"])


def release(conn, reservation_ids: list[int], cancelled_by: str) -> None:
    """Cancel reservations and free their seats, inside the caller's transaction."""
    conn.execute(
        "UPDATE reservations SET status = 'cancelled', cancelled_at = now(), cancelled_by = %s "
        "WHERE id = ANY(%s)",
        [cancelled_by, reservation_ids],
    )
    conn.execute(
        "UPDATE reservation_seats SET released_at = now() WHERE reservation_id = ANY(%s)",
        [reservation_ids],
    )


@router.post("", status_code=201)
def reserve(body: ReservationIn, user: dict = Depends(current_user)):
    """All requested seats are booked, or none are."""
    # A consistent insert order stops two overlapping requests from deadlocking.
    seat_ids = sorted(body.seat_ids)
    try:
        with transaction() as conn:
            # FOR SHARE: bookings run in parallel, but an admin cannot cancel
            # or move this showtime until they finish.
            show = conn.execute(
                "SELECT id, auditorium_id, price_minor, cancelled_at, starts_at <= clock_timestamp() AS started "
                "FROM showtimes WHERE id = %s FOR SHARE",
                [body.showtime_id],
            ).fetchone()
            if show is None or show["cancelled_at"]:
                raise HTTPException(404, "Showtime not found")
            if show["started"]:
                raise HTTPException(409, "Showtime has already started")

            found = conn.execute(
                "SELECT count(*) AS n FROM seats WHERE id = ANY(%s) AND auditorium_id = %s",
                [seat_ids, show["auditorium_id"]],
            ).fetchone()["n"]
            if found != len(seat_ids):
                raise HTTPException(422, "Some seats do not exist in this showtime's auditorium")

            reservation_id = conn.execute(
                "INSERT INTO reservations (user_id, showtime_id, total_minor) VALUES (%s, %s, %s) RETURNING id",
                [user["id"], show["id"], show["price_minor"] * len(seat_ids)],
            ).fetchone()["id"]
            # No "is it free?" check first: that would race. The unique index decides.
            conn.cursor().executemany(
                "INSERT INTO reservation_seats (reservation_id, showtime_id, auditorium_id, seat_id, price_minor) "
                "VALUES (%s, %s, %s, %s, %s)",
                [(reservation_id, show["id"], show["auditorium_id"], s, show["price_minor"]) for s in seat_ids],
            )
            return conn.execute(f"{RESERVATION_SELECT} WHERE r.id = %s", [reservation_id]).fetchone()
    except errors.UniqueViolation:
        raise HTTPException(409, "One or more of those seats has just been taken")


@router.get("/me")
def my_reservations(
    when: Literal["all", "upcoming", "past"] = "all",
    user: dict = Depends(current_user),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    condition = {"all": "TRUE", "upcoming": "s.starts_at > now()", "past": "s.starts_at <= now()"}[when]
    with transaction() as conn:
        return conn.execute(
            f"{RESERVATION_SELECT} WHERE r.user_id = %s AND {condition} "
            "ORDER BY s.starts_at DESC, r.id DESC LIMIT %s OFFSET %s",
            [user["id"], limit, offset],
        ).fetchall()


@router.delete("/{reservation_id}")
def cancel(reservation_id: int, user: dict = Depends(current_user)):
    with transaction() as conn:
        # Someone else's reservation looks exactly like a missing one.
        owned = conn.execute(
            "SELECT showtime_id FROM reservations WHERE id = %s AND user_id = %s",
            [reservation_id, user["id"]],
        ).fetchone()
        if owned is None:
            raise HTTPException(404, "Reservation not found")
        # Lock order is always showtime, then reservation (same as admin cancellation).
        show = conn.execute(
            "SELECT starts_at <= clock_timestamp() AS started FROM showtimes WHERE id = %s FOR SHARE",
            [owned["showtime_id"]],
        ).fetchone()
        status = conn.execute(
            "SELECT status FROM reservations WHERE id = %s FOR UPDATE", [reservation_id]
        ).fetchone()["status"]
        if status == "cancelled":
            raise HTTPException(409, "Reservation is already cancelled")
        if show["started"]:
            raise HTTPException(409, "Only upcoming reservations can be cancelled")
        release(conn, [reservation_id], "user")
        return conn.execute(f"{RESERVATION_SELECT} WHERE r.id = %s", [reservation_id]).fetchone()
