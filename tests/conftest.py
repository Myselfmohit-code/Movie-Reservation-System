"""Tests run against a real PostgreSQL and a real HTTP server.

TEST_DATABASE_URL must name a database containing "test": its tables are DROPPED.
"""
import os
import socket
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

TEST_URL = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/cinema_test")
if "test" not in TEST_URL.rsplit("/", 1)[-1]:
    raise RuntimeError("Refusing to run: TEST_DATABASE_URL must point at a test database")
os.environ["DATABASE_URL"] = TEST_URL
os.environ["JWT_SECRET"] = "test-secret-" + "x" * 32
os.environ["MEDIA_DIR"] = tempfile.mkdtemp()
os.environ["CINEMA_TZ"] = "Asia/Kolkata"

import httpx  # noqa: E402
import psycopg  # noqa: E402
import uvicorn  # noqa: E402

from app.main import app  # noqa: E402
from app.security import hash_password  # noqa: E402

PASSWORD = "correct-horse-battery"
SCHEMA = (Path(__file__).parent.parent / "schema.sql").read_text()


@pytest.fixture(scope="session")
def base_url():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 15
    while not server.started:
        if time.time() > deadline or not thread.is_alive():
            raise RuntimeError("Test server did not start; is PostgreSQL running?")
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join()


@pytest.fixture
def db():
    with psycopg.connect(TEST_URL, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
        conn.execute(SCHEMA)
        yield conn


class Api:
    def __init__(self, base_url, db):
        self.base_url = base_url
        self.db = db
        self.http = httpx.Client(base_url=base_url, timeout=30)

    def user(self, email, role="user"):
        """Create an account and return its auth headers."""
        self.db.execute(
            "INSERT INTO users (email, password_hash, role) VALUES (%s, %s, %s)",
            [email, hash_password(PASSWORD), role],
        )
        response = self.http.post("/auth/login", json={"email": email, "password": PASSWORD})
        return {"Authorization": f"Bearer {response.json()['access_token']}"}

    def post(self, url, headers, json, expect=201):
        response = self.http.post(url, headers=headers, json=json)
        assert response.status_code == expect, response.text
        return response.json()


@pytest.fixture
def api(base_url, db):
    client = Api(base_url, db)
    yield client
    client.http.close()


def future(days=2, hours=0):
    return (datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=days, hours=hours)).isoformat()


@pytest.fixture
def world(api):
    """An admin, two users, a movie, a 2x5 hall and one upcoming showtime."""
    admin = api.user("admin@example.com", "admin")
    genre = api.post("/admin/genres", admin, {"name": "Drama"})
    movie = api.post("/admin/movies", admin, {
        "title": "Test Film", "description": "d", "duration_minutes": 120, "genre_ids": [genre["id"]]})
    hall = api.post("/admin/auditoriums", admin, {"name": "One", "rows": 2, "seats_per_row": 5})
    show = api.post("/admin/showtimes", admin, {
        "movie_id": movie["id"], "auditorium_id": hall["id"], "starts_at": future(), "price_minor": 20000})
    seats = [s["id"] for s in api.http.get(f"/showtimes/{show['id']}/seats").json()["seats"]]
    return {
        "admin": admin, "alice": api.user("alice@example.com"), "bob": api.user("bob@example.com"),
        "genre": genre, "movie": movie, "hall": hall, "show": show, "seats": seats,
    }
