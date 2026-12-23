# Movie Reservation Service

FastAPI + PostgreSQL, with hand-written SQL (no ORM).

## Run it

Needs Python 3.11+ and PostgreSQL 13+ (or Docker for the database).

```bash
docker compose up -d db
python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -r requirements.txt
docker compose exec db createdb -U postgres cinema_test

export DATABASE_URL=postgresql://postgres:postgres@localhost:5432/cinema
export JWT_SECRET=$(python -c "import secrets; print(secrets.token_hex(32))")
export ADMIN_EMAIL=admin@example.com
export ADMIN_PASSWORD='choose-a-real-password'

python seed.py --demo              # tables, first admin, sample movies
uvicorn app.main:app --reload      # interactive docs: http://localhost:8000/docs
pytest                             # drops and rebuilds the tables in cinema_test
```

In `/docs`, call `POST /auth/login`, press **Authorize** and paste the token.

Optional settings: `CINEMA_TZ` (Asia/Kolkata), `CLEANING_MINUTES` (15), `TOKEN_MINUTES` (60),
`MEDIA_DIR` (media). Prices are integers in minor units (25000 = ₹250).

## Endpoints

| Who | Method and path | Purpose |
|---|---|---|
| Anyone | `POST /auth/signup`, `POST /auth/login` | Account and token |
| Anyone | `GET /movies`, `/movies/{id}`, `/genres` | Browse, filter by genre |
| Anyone | `GET /schedule?date=YYYY-MM-DD` | Movies and showtimes on a date |
| Anyone | `GET /showtimes/{id}/seats` | Seat map |
| User | `GET /auth/me` | Current account |
| User | `POST /reservations` | Book 1 to 8 seats |
| User | `GET /reservations/me?when=upcoming` | Own reservations |
| User | `DELETE /reservations/{id}` | Cancel before the show starts |
| Admin | `GET /admin/users`, `POST /admin/users/{id}/promote` | Roles |
| Admin | `POST /admin/genres`, `/admin/movies`; `PATCH`, `DELETE /admin/movies/{id}` | Catalogue |
| Admin | `PUT /admin/movies/{id}/poster` | JPEG, PNG or WebP, up to 5 MB |
| Admin | `GET`, `POST /admin/auditoriums` | Halls and seats |
| Admin | `POST /admin/showtimes`; `PATCH`, `DELETE /admin/showtimes/{id}` | Scheduling |
| Admin | `GET /admin/reservations` | All reservations, with filters |
| Admin | `GET /admin/reports/showtimes`, `/movies` `?date_from=&date_to=` | Capacity, occupancy, revenue |

## Data model

```
users ──< reservations >── showtimes >── movies >──< genres
                │               │
                │               └──> auditoriums ──< seats
                └──< reservation_seats >──────────────┘
```

`reservation_seats` is the important table: one row per seat per booking.

## Design decisions

**Overbooking.** A partial unique index on `(showtime_id, seat_id) WHERE released_at IS NULL`
allows one active claim per seat. The booking code does not check availability first, because two
requests could both see a seat as free. It inserts, and the loser gets a 409. The whole booking is
one transaction, so it is all or nothing. Seats are inserted in sorted order to avoid deadlocks.
Cancelling sets `released_at`, which frees the seat and keeps the history.

**Scheduling.** An exclusion constraint rejects overlapping time ranges in one auditorium.
`ends_at` = start + film length + cleaning time.

**Locking.** Booking and user cancellation lock the showtime `FOR SHARE`, so they run in parallel.
Admin changes lock it `FOR UPDATE`, so a show cannot be cancelled while a booking is half done.

**Auth.** Argon2 password hashes and short-lived JWTs. The role is read from the database on each
request, so a promotion applies immediately. Signup cannot set a role.

**Reporting.** Seats are aggregated in CTEs before joining, so revenue and capacity are not
multiplied by joins. `GROUPING SETS` produces per-movie rows and the grand total in one query.

**Business rules chosen where the brief was silent**

- Deleting a movie archives it. It is refused while the movie has upcoming showtimes.
- Cancelling a showtime cancels its reservations (`cancelled_by = 'theater'`).
- A showtime with any reservation cannot change time or hall. Its price can change, and existing
  bookings keep the price they paid.
- Booking and cancellation close when the show starts.
- Revenue means the value of confirmed seats. There is no payment step.

## Not included (needed before real use)

- Rate limiting on login and signup, password reset, email verification, token revocation
- Seat holds during checkout (add when you add payments: a `held` status with an expiry)
- A per-user cap per show: 8 seats is per reservation, not per person
- Schema migrations (`schema.sql` only creates missing objects; use Alembic or similar)
- HTTPS and object storage for posters
