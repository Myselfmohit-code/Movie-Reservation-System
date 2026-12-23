"""Admin reporting. Date ranges refer to the SHOW date in the cinema's timezone, inclusive.

Revenue is the value of confirmed seats at the price paid. There is no payment
processing, so it is booked value rather than money collected.
"""
from datetime import date, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from ..db import transaction
from ..queries import RESERVATION_SELECT
from ..security import require_admin
from .catalog import day_start

router = APIRouter(prefix="/admin", tags=["reports"], dependencies=[Depends(require_admin)])

# One row per live showtime. Seats are aggregated BEFORE joining, so joins cannot
# multiply rows and inflate capacity or revenue.
SHOW_STATS = """
WITH shows AS (
    SELECT * FROM showtimes
    WHERE cancelled_at IS NULL AND starts_at >= %(start)s AND starts_at < %(end)s
),
capacity AS (
    SELECT auditorium_id, count(*) AS capacity FROM seats GROUP BY auditorium_id
),
sold AS (
    SELECT showtime_id, count(*) AS reserved, sum(price_minor) AS revenue_minor
    FROM reservation_seats
    WHERE released_at IS NULL AND showtime_id IN (SELECT id FROM shows)
    GROUP BY showtime_id
),
stats AS (
    SELECT s.id AS showtime_id, s.movie_id, m.title, s.starts_at, a.name AS auditorium,
           c.capacity,
           coalesce(x.reserved, 0) AS reserved,
           coalesce(x.revenue_minor, 0) AS revenue_minor
    FROM shows s
    JOIN movies m ON m.id = s.movie_id
    JOIN auditoriums a ON a.id = s.auditorium_id
    JOIN capacity c ON c.auditorium_id = s.auditorium_id
    LEFT JOIN sold x ON x.showtime_id = s.id
)
"""


def _range(date_from: date, date_to: date) -> dict:
    if not date(2000, 1, 1) <= date_from <= date_to <= date(2100, 1, 1):
        raise HTTPException(422, "Invalid date range")
    return {"start": day_start(date_from), "end": day_start(date_to + timedelta(days=1))}


@router.get("/reports/showtimes")
def showtime_report(date_from: date, date_to: date):
    with transaction() as conn:
        return conn.execute(
            SHOW_STATS
            + "SELECT *, round(100.0 * reserved / capacity, 1)::float AS occupancy_pct "
            "FROM stats ORDER BY starts_at, showtime_id",
            _range(date_from, date_to),
        ).fetchall()


@router.get("/reports/movies")
def movie_report(date_from: date, date_to: date):
    """Per-movie totals plus a grand total, ranked by revenue."""
    with transaction() as conn:
        rows = conn.execute(
            SHOW_STATS
            + """
            SELECT movie_id, title, count(*) AS showtimes,
                   sum(capacity)::bigint AS capacity,
                   sum(reserved)::bigint AS reserved,
                   sum(revenue_minor)::bigint AS revenue_minor,
                   round(100.0 * sum(reserved) / nullif(sum(capacity), 0), 1)::float AS occupancy_pct,
                   GROUPING(movie_id) AS is_total
            FROM stats
            GROUP BY GROUPING SETS ((movie_id, title), ())
            ORDER BY is_total, revenue_minor DESC, title
            """,
            _range(date_from, date_to),
        ).fetchall()
    movies, totals = [], None
    for row in rows:
        if row.pop("is_total"):
            del row["movie_id"], row["title"]
            # With no shows, SQL sums are NULL; report zeros instead.
            totals = {k: v or 0 for k, v in row.items()}
        else:
            movies.append(row)
    return {"movies": movies, "totals": totals}


@router.get("/reservations")
def all_reservations(
    status: Literal["confirmed", "cancelled"] | None = None,
    showtime_id: int | None = None,
    movie_id: int | None = None,
    user_id: int | None = None,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    with transaction() as conn:
        return conn.execute(
            RESERVATION_SELECT
            + """
            WHERE (%(status)s::text IS NULL OR r.status = %(status)s)
              AND (%(showtime_id)s::bigint IS NULL OR r.showtime_id = %(showtime_id)s)
              AND (%(movie_id)s::bigint IS NULL OR s.movie_id = %(movie_id)s)
              AND (%(user_id)s::bigint IS NULL OR r.user_id = %(user_id)s)
            ORDER BY r.created_at DESC, r.id DESC
            LIMIT %(limit)s OFFSET %(offset)s
            """,
            {
                "status": status, "showtime_id": showtime_id, "movie_id": movie_id,
                "user_id": user_id, "limit": limit, "offset": offset,
            },
        ).fetchall()
