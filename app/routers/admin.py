"""Catalogue, scheduling and user management. Every route requires the admin role."""
import string
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile
from psycopg import errors

from .. import config
from ..db import transaction
from ..queries import MOVIE_SELECT
from ..schemas import AuditoriumIn, GenreIn, MovieIn, MoviePatch, ShowtimeIn, ShowtimePatch
from ..security import require_admin
from .reservations import release

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin)])

HAS_UPCOMING = (
    "SELECT EXISTS (SELECT 1 FROM showtimes WHERE movie_id = %s "
    "AND cancelled_at IS NULL AND ends_at > now()) AS yes"
)


# ---- users ----

@router.get("/users")
def list_users(email: str | None = None, limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
    with transaction() as conn:
        return conn.execute(
            "SELECT id, email, role, created_at FROM users "
            "WHERE %(email)s::text IS NULL OR lower(email) = lower(%(email)s::text) "
            "ORDER BY id LIMIT %(limit)s OFFSET %(offset)s",
            {"email": email, "limit": limit, "offset": offset},
        ).fetchall()


@router.post("/users/{user_id}/promote")
def promote(user_id: int):
    with transaction() as conn:
        user = conn.execute(
            "UPDATE users SET role = 'admin' WHERE id = %s RETURNING id, email, role", [user_id]
        ).fetchone()
    if user is None:
        raise HTTPException(404, "User not found")
    return user


# ---- genres and movies ----

@router.post("/genres", status_code=201)
def create_genre(body: GenreIn):
    try:
        with transaction() as conn:
            return conn.execute("INSERT INTO genres (name) VALUES (%s) RETURNING id, name", [body.name]).fetchone()
    except errors.UniqueViolation:
        raise HTTPException(409, "Genre already exists")


def _set_genres(conn, movie_id: int, genre_ids: list[int]) -> None:
    conn.execute("DELETE FROM movie_genres WHERE movie_id = %s", [movie_id])
    try:
        conn.execute(
            "INSERT INTO movie_genres (movie_id, genre_id) SELECT %s, unnest(%s::bigint[])",
            [movie_id, sorted(set(genre_ids))],
        )
    except errors.ForeignKeyViolation:
        raise HTTPException(422, "Unknown genre id")


def _lock_movie(conn, movie_id: int) -> dict:
    movie = conn.execute(
        "SELECT * FROM movies WHERE id = %s AND archived_at IS NULL FOR UPDATE", [movie_id]
    ).fetchone()
    if movie is None:
        raise HTTPException(404, "Movie not found")
    return movie


def _movie(conn, movie_id: int) -> dict:
    return conn.execute(f"{MOVIE_SELECT} WHERE m.id = %s", [movie_id]).fetchone()


@router.post("/movies", status_code=201)
def create_movie(body: MovieIn):
    with transaction() as conn:
        movie_id = conn.execute(
            "INSERT INTO movies (title, description, duration_minutes) VALUES (%s, %s, %s) RETURNING id",
            [body.title, body.description, body.duration_minutes],
        ).fetchone()["id"]
        _set_genres(conn, movie_id, body.genre_ids)
        return _movie(conn, movie_id)


@router.patch("/movies/{movie_id}")
def update_movie(movie_id: int, body: MoviePatch):
    changes = body.model_dump(exclude_unset=True)
    with transaction() as conn:
        movie = _lock_movie(conn, movie_id)
        duration = changes.get("duration_minutes", movie["duration_minutes"])
        if duration != movie["duration_minutes"] and conn.execute(HAS_UPCOMING, [movie_id]).fetchone()["yes"]:
            raise HTTPException(409, "Cancel upcoming showtimes before changing the duration")
        merged = {**movie, **changes}
        conn.execute(
            "UPDATE movies SET title = %s, description = %s, duration_minutes = %s WHERE id = %s",
            [merged["title"], merged["description"], duration, movie_id],
        )
        if "genre_ids" in changes:
            _set_genres(conn, movie_id, changes["genre_ids"])
        return _movie(conn, movie_id)


@router.delete("/movies/{movie_id}", status_code=204)
def delete_movie(movie_id: int):
    with transaction() as conn:
        _lock_movie(conn, movie_id)
        if conn.execute(HAS_UPCOMING, [movie_id]).fetchone()["yes"]:
            raise HTTPException(409, "Movie has upcoming showtimes; cancel them first")
        conn.execute("UPDATE movies SET archived_at = now() WHERE id = %s", [movie_id])


def _sniff_image(data: bytes) -> str | None:
    """Trust the file's bytes, not the client's filename or content type."""
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


@router.put("/movies/{movie_id}/poster")
def upload_poster(movie_id: int, file: UploadFile):
    data = file.file.read(config.MAX_POSTER_BYTES + 1)
    if len(data) > config.MAX_POSTER_BYTES:
        raise HTTPException(413, "Poster must be 5 MB or smaller")
    extension = _sniff_image(data)
    if extension is None:
        raise HTTPException(415, "Poster must be a JPEG, PNG or WebP image")

    path = config.MEDIA_DIR / f"{uuid.uuid4().hex}.{extension}"
    old = None
    try:
        with transaction() as conn:
            old = _lock_movie(conn, movie_id)["poster_filename"]
            path.write_bytes(data)
            conn.execute("UPDATE movies SET poster_filename = %s WHERE id = %s", [path.name, movie_id])
            movie = _movie(conn, movie_id)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    if old:
        (config.MEDIA_DIR / old).unlink(missing_ok=True)
    return movie


# ---- auditoriums ----

@router.get("/auditoriums")
def list_auditoriums():
    with transaction() as conn:
        return conn.execute(
            "SELECT a.id, a.name, count(s.id) AS capacity FROM auditoriums a "
            "LEFT JOIN seats s ON s.auditorium_id = a.id GROUP BY a.id ORDER BY a.id"
        ).fetchall()


@router.post("/auditoriums", status_code=201)
def create_auditorium(body: AuditoriumIn):
    try:
        with transaction() as conn:
            hall = conn.execute(
                "INSERT INTO auditoriums (name) VALUES (%s) RETURNING id, name", [body.name]
            ).fetchone()
            conn.execute(
                "INSERT INTO seats (auditorium_id, row_label, seat_number) "
                "SELECT %s, r, n FROM unnest(%s::text[]) r CROSS JOIN generate_series(1, %s) n",
                [hall["id"], list(string.ascii_uppercase[: body.rows]), body.seats_per_row],
            )
            return {**hall, "capacity": body.rows * body.seats_per_row}
    except errors.UniqueViolation:
        raise HTTPException(409, "Auditorium name already exists")


# ---- showtimes ----

def _ends_at(conn, movie_id: int, starts_at: datetime) -> datetime:
    # FOR SHARE stops the movie being deleted or re-timed while we schedule it.
    movie = conn.execute(
        "SELECT duration_minutes FROM movies WHERE id = %s AND archived_at IS NULL FOR SHARE", [movie_id]
    ).fetchone()
    if movie is None:
        raise HTTPException(404, "Movie not found")
    return starts_at + timedelta(minutes=movie["duration_minutes"] + config.CLEANING_MINUTES)


def _lock_hall(conn, auditorium_id: int) -> None:
    """Scheduling is serialised per hall, so competing inserts cannot deadlock."""
    if conn.execute("SELECT 1 FROM auditoriums WHERE id = %s FOR NO KEY UPDATE", [auditorium_id]).fetchone() is None:
        raise HTTPException(404, "Auditorium not found")


def _require_future(starts_at: datetime) -> None:
    if starts_at <= datetime.now(timezone.utc):
        raise HTTPException(422, "starts_at must be in the future")


def _lock_upcoming_show(conn, showtime_id: int) -> dict:
    show = conn.execute(
        "SELECT *, starts_at <= clock_timestamp() AS started FROM showtimes WHERE id = %s FOR UPDATE",
        [showtime_id],
    ).fetchone()
    if show is None or show["cancelled_at"]:
        raise HTTPException(404, "Showtime not found")
    if show["started"]:
        raise HTTPException(409, "A showtime that has started cannot be changed")
    return show


SHOW_COLUMNS = "id, movie_id, auditorium_id, starts_at, ends_at, price_minor"


@router.post("/showtimes", status_code=201)
def create_showtime(body: ShowtimeIn):
    _require_future(body.starts_at)
    with transaction() as conn:
        ends_at = _ends_at(conn, body.movie_id, body.starts_at)
        _lock_hall(conn, body.auditorium_id)
        # An overlap raises ExclusionViolation, mapped to 409 in main.py.
        return conn.execute(
            "INSERT INTO showtimes (movie_id, auditorium_id, starts_at, ends_at, price_minor) "
            f"VALUES (%s, %s, %s, %s, %s) RETURNING {SHOW_COLUMNS}",
            [body.movie_id, body.auditorium_id, body.starts_at, ends_at, body.price_minor],
        ).fetchone()


@router.patch("/showtimes/{showtime_id}")
def update_showtime(showtime_id: int, body: ShowtimePatch):
    changes = body.model_dump(exclude_unset=True)
    with transaction() as conn:
        show = _lock_upcoming_show(conn, showtime_id)
        new = {**show, **changes}
        moved = new["starts_at"] != show["starts_at"] or new["auditorium_id"] != show["auditorium_id"]
        if moved:
            if conn.execute("SELECT 1 FROM reservations WHERE showtime_id = %s LIMIT 1", [showtime_id]).fetchone():
                raise HTTPException(409, "Showtime has reservations; cancel it and create a new one")
            _require_future(new["starts_at"])
            new["ends_at"] = _ends_at(conn, show["movie_id"], new["starts_at"])
            _lock_hall(conn, new["auditorium_id"])
        # A new price applies to future bookings only.
        return conn.execute(
            "UPDATE showtimes SET auditorium_id = %s, starts_at = %s, ends_at = %s, price_minor = %s "
            f"WHERE id = %s RETURNING {SHOW_COLUMNS}",
            [new["auditorium_id"], new["starts_at"], new["ends_at"], new["price_minor"], showtime_id],
        ).fetchone()


@router.delete("/showtimes/{showtime_id}")
def cancel_showtime(showtime_id: int):
    """Cancels the show and every reservation for it, atomically."""
    with transaction() as conn:
        _lock_upcoming_show(conn, showtime_id)
        ids = [
            row["id"]
            for row in conn.execute(
                "SELECT id FROM reservations WHERE showtime_id = %s AND status = 'confirmed' FOR UPDATE",
                [showtime_id],
            )
        ]
        release(conn, ids, "theater")
        conn.execute("UPDATE showtimes SET cancelled_at = now() WHERE id = %s", [showtime_id])
    return {"showtime_id": showtime_id, "cancelled_reservations": len(ids)}
