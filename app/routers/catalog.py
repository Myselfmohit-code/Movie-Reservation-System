"""Public, read-only browsing."""
from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, HTTPException, Query

from .. import config
from ..db import transaction
from ..queries import GENRE_FILTER, MOVIE_SELECT

router = APIRouter(tags=["browse"])


def day_start(day: date) -> datetime:
    """Midnight at the cinema, which is not the same instant as midnight UTC."""
    return datetime.combine(day, time.min, tzinfo=config.CINEMA_TZ)


@router.get("/genres")
def list_genres():
    with transaction() as conn:
        return conn.execute("SELECT id, name FROM genres ORDER BY name").fetchall()


@router.get("/movies")
def list_movies(genre: str | None = None, limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
    with transaction() as conn:
        return conn.execute(
            f"{MOVIE_SELECT} WHERE m.archived_at IS NULL AND {GENRE_FILTER} "
            "ORDER BY m.title, m.id LIMIT %(limit)s OFFSET %(offset)s",
            {"genre": genre, "limit": limit, "offset": offset},
        ).fetchall()


@router.get("/movies/{movie_id}")
def get_movie(movie_id: int):
    with transaction() as conn:
        movie = conn.execute(f"{MOVIE_SELECT} WHERE m.id = %s AND m.archived_at IS NULL", [movie_id]).fetchone()
    if movie is None:
        raise HTTPException(404, "Movie not found")
    return movie


@router.get("/schedule")
def schedule(day: date = Query(alias="date"), genre: str | None = None):
    """Movies playing on a date, each with its showtimes and seats left."""
    if not date(2000, 1, 1) <= day <= date(2100, 1, 1):
        raise HTTPException(422, "date out of range")
    params = {"start": day_start(day), "end": day_start(day + timedelta(days=1)), "genre": genre}
    with transaction() as conn:
        rows = conn.execute(
            f"""
            WITH day_shows AS (
                SELECT * FROM showtimes
                WHERE starts_at >= %(start)s AND starts_at < %(end)s AND cancelled_at IS NULL
            ),
            taken AS (
                SELECT showtime_id, count(*) AS n FROM reservation_seats
                WHERE released_at IS NULL AND showtime_id IN (SELECT id FROM day_shows)
                GROUP BY showtime_id
            ),
            capacity AS (
                SELECT auditorium_id, count(*) AS n FROM seats GROUP BY auditorium_id
            )
            SELECT mv.*, s.id AS showtime_id, s.starts_at, s.price_minor, a.name AS auditorium,
                   c.n - coalesce(t.n, 0) AS available_seats
            FROM day_shows s
            JOIN ({MOVIE_SELECT} WHERE {GENRE_FILTER}) mv ON mv.id = s.movie_id
            JOIN auditoriums a ON a.id = s.auditorium_id
            JOIN capacity c ON c.auditorium_id = s.auditorium_id
            LEFT JOIN taken t ON t.showtime_id = s.id
            ORDER BY mv.title, mv.id, s.starts_at
            """,
            params,
        ).fetchall()

    movies: dict[int, dict] = {}
    show_keys = ("showtime_id", "starts_at", "price_minor", "auditorium", "available_seats")
    for row in rows:
        movie = movies.setdefault(
            row["id"], {**{k: v for k, v in row.items() if k not in show_keys}, "showtimes": []}
        )
        show = {k: row[k] for k in show_keys}
        show["starts_at"] = show["starts_at"].astimezone(config.CINEMA_TZ)
        movie["showtimes"].append(show)
    return {"date": day, "timezone": config.CINEMA_TZ.key, "movies": list(movies.values())}


@router.get("/showtimes/{showtime_id}/seats")
def seat_map(showtime_id: int):
    """A snapshot for display. Booking re-checks availability atomically."""
    with transaction() as conn:
        show = conn.execute(
            "SELECT id, auditorium_id, starts_at, price_minor FROM showtimes "
            "WHERE id = %s AND cancelled_at IS NULL",
            [showtime_id],
        ).fetchone()
        if show is None:
            raise HTTPException(404, "Showtime not found")
        seats = conn.execute(
            """
            SELECT st.id, st.row_label, st.seat_number, rs.seat_id IS NULL AS available
            FROM seats st
            LEFT JOIN reservation_seats rs
              ON rs.seat_id = st.id AND rs.showtime_id = %s AND rs.released_at IS NULL
            WHERE st.auditorium_id = %s
            ORDER BY st.row_label, st.seat_number
            """,
            [showtime_id, show["auditorium_id"]],
        ).fetchall()
    return {
        "showtime_id": show["id"],
        "starts_at": show["starts_at"].astimezone(config.CINEMA_TZ),
        "price_minor": show["price_minor"],
        "seats": seats,
    }
