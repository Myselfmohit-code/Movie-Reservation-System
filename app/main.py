from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg import errors

from . import config
from .db import pool
from .routers import admin, auth, catalog, reports, reservations


@asynccontextmanager
async def lifespan(app: FastAPI):
    pool.open(wait=True)
    yield
    pool.close()


app = FastAPI(title="Movie Reservation Service", lifespan=lifespan)
for module in (auth, catalog, reservations, admin, reports):
    app.include_router(module.router)

config.MEDIA_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/posters", StaticFiles(directory=config.MEDIA_DIR), name="posters")


@app.middleware("http")
async def no_sniff(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.exception_handler(errors.ExclusionViolation)
def overlap(request: Request, exc: errors.ExclusionViolation):
    return JSONResponse({"detail": "That auditorium already has a showtime in this time slot"}, status_code=409)


@app.exception_handler(errors.DataError)
def bad_data(request: Request, exc: errors.DataError):
    # e.g. a NUL byte, which PostgreSQL cannot store in text
    return JSONResponse({"detail": "Invalid input value"}, status_code=422)
