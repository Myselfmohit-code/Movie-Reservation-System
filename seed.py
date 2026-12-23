"""Create the tables, the first admin, and optionally demo data. Safe to run again.

    ADMIN_EMAIL=... ADMIN_PASSWORD=... python seed.py [--demo]
"""
import os
import sys
from datetime import datetime, time, timedelta
from pathlib import Path

from app import config
from app.db import pool, transaction
from app.routers.admin import create_auditorium, create_movie, create_showtime
from app.schemas import AuditoriumIn, Credentials, MovieIn, ShowtimeIn
from app.security import hash_password

GENRES = ["Action", "Comedy", "Drama", "Horror", "Romance", "Sci-Fi", "Animation", "Thriller"]


def main(demo: bool) -> None:
    # Validates the admin's email and password with the same rules as signup.
    admin = Credentials(email=os.environ.get("ADMIN_EMAIL", ""), password=os.environ.get("ADMIN_PASSWORD", ""))
    pool.open(wait=True)
    with transaction() as conn:
        conn.execute((Path(__file__).parent / "schema.sql").read_text())
        for name in GENRES:
            conn.execute("INSERT INTO genres (name) VALUES (%s) ON CONFLICT DO NOTHING", [name])
        created = conn.execute(
            "INSERT INTO users (email, password_hash, role) VALUES (%s, %s, 'admin') "
            "ON CONFLICT DO NOTHING RETURNING id",
            [admin.email.lower(), hash_password(admin.password)],
        ).fetchone()
    print("Admin created" if created else "That email already exists; account left unchanged")

    if demo:
        add_demo_data()
    pool.close()


def add_demo_data() -> None:
    with transaction() as conn:
        if conn.execute("SELECT 1 FROM movies LIMIT 1").fetchone():
            print("Movies already present; skipping demo data")
            return
        genres = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM genres")}
    hall = create_auditorium(AuditoriumIn(name="Screen 1", rows=8, seats_per_row=12))
    films = [
        ("The Last Orbit", "A stranded crew races to get home.", 128, ["Sci-Fi", "Drama"]),
        ("Monsoon Wedding Crashers", "Two cousins, one guest list.", 112, ["Comedy", "Romance"]),
    ]
    tomorrow = datetime.now(config.CINEMA_TZ).date() + timedelta(days=1)
    for (title, description, minutes, names), hour in zip(films, (14, 18)):
        movie = create_movie(
            MovieIn(title=title, description=description, duration_minutes=minutes,
                    genre_ids=[genres[n] for n in names])
        )
        for day in range(3):
            starts = datetime.combine(tomorrow + timedelta(days=day), time(hour), tzinfo=config.CINEMA_TZ)
            create_showtime(ShowtimeIn(movie_id=movie["id"], auditorium_id=hall["id"],
                                       starts_at=starts, price_minor=25000))
    print(f"Demo data added: showtimes from {tomorrow}")


if __name__ == "__main__":
    main("--demo" in sys.argv)
