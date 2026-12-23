import os
from pathlib import Path
from zoneinfo import ZoneInfo

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/cinema")
JWT_SECRET = os.environ.get("JWT_SECRET", "")
if len(JWT_SECRET) < 32:
    raise RuntimeError("Set JWT_SECRET to a random string of at least 32 characters")

TOKEN_MINUTES = int(os.environ.get("TOKEN_MINUTES", "60"))
CINEMA_TZ = ZoneInfo(os.environ.get("CINEMA_TZ", "Asia/Kolkata"))
CLEANING_MINUTES = int(os.environ.get("CLEANING_MINUTES", "15"))
MEDIA_DIR = Path(os.environ.get("MEDIA_DIR", "media"))
MAX_POSTER_BYTES = 5 * 1024 * 1024
MAX_SEATS_PER_RESERVATION = 8
