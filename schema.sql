-- Needed so an exclusion constraint can combine "=" on an integer with "&&" on a range.
CREATE EXTENSION IF NOT EXISTS btree_gist;

CREATE TABLE IF NOT EXISTS users (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email         text NOT NULL,
    password_hash text NOT NULL,
    role          text NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin')),
    created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS users_email_key ON users (lower(email));

CREATE TABLE IF NOT EXISTS genres (
    id   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name text NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS genres_name_key ON genres (lower(name));

CREATE TABLE IF NOT EXISTS movies (
    id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    title            text NOT NULL,
    description      text NOT NULL,
    duration_minutes integer NOT NULL CHECK (duration_minutes BETWEEN 1 AND 600),
    poster_filename  text,
    archived_at      timestamptz,            -- soft delete, keeps sales history intact
    created_at       timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS movie_genres (
    movie_id bigint NOT NULL REFERENCES movies ON DELETE CASCADE,
    genre_id bigint NOT NULL REFERENCES genres ON DELETE RESTRICT,
    PRIMARY KEY (movie_id, genre_id)
);

CREATE TABLE IF NOT EXISTS auditoriums (
    id   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name text NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS seats (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    auditorium_id bigint NOT NULL REFERENCES auditoriums,
    row_label     text NOT NULL,
    seat_number   integer NOT NULL CHECK (seat_number > 0),
    UNIQUE (auditorium_id, row_label, seat_number),
    UNIQUE (id, auditorium_id)
);

CREATE TABLE IF NOT EXISTS showtimes (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    movie_id      bigint NOT NULL REFERENCES movies,
    auditorium_id bigint NOT NULL REFERENCES auditoriums,
    starts_at     timestamptz NOT NULL,
    ends_at       timestamptz NOT NULL,      -- includes the cleaning buffer
    price_minor   integer NOT NULL CHECK (price_minor >= 0),
    cancelled_at  timestamptz,
    CHECK (ends_at > starts_at),
    UNIQUE (id, auditorium_id),
    -- One hall cannot run two live shows at once. [) ranges allow back-to-back shows.
    CONSTRAINT showtimes_no_overlap EXCLUDE USING gist (
        auditorium_id WITH =,
        tstzrange(starts_at, ends_at) WITH &&
    ) WHERE (cancelled_at IS NULL)
);
CREATE INDEX IF NOT EXISTS showtimes_starts_at_idx ON showtimes (starts_at);
CREATE INDEX IF NOT EXISTS showtimes_movie_idx ON showtimes (movie_id);

CREATE TABLE IF NOT EXISTS reservations (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id      bigint NOT NULL REFERENCES users,
    showtime_id  bigint NOT NULL REFERENCES showtimes,
    status       text NOT NULL DEFAULT 'confirmed' CHECK (status IN ('confirmed', 'cancelled')),
    total_minor  integer NOT NULL CHECK (total_minor >= 0),
    created_at   timestamptz NOT NULL DEFAULT now(),
    cancelled_at timestamptz,
    cancelled_by text CHECK (cancelled_by IN ('user', 'theater')),
    UNIQUE (id, showtime_id),
    CHECK ((status = 'cancelled') = (cancelled_at IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS reservations_user_idx ON reservations (user_id);
CREATE INDEX IF NOT EXISTS reservations_showtime_idx ON reservations (showtime_id);

CREATE TABLE IF NOT EXISTS reservation_seats (
    reservation_id bigint NOT NULL,
    showtime_id    bigint NOT NULL,
    auditorium_id  bigint NOT NULL,
    seat_id        bigint NOT NULL,
    price_minor    integer NOT NULL CHECK (price_minor >= 0),  -- price at time of booking
    released_at    timestamptz,                                -- set on cancellation
    PRIMARY KEY (reservation_id, seat_id),
    -- The composite keys make it impossible to book a seat from a different hall.
    FOREIGN KEY (reservation_id, showtime_id) REFERENCES reservations (id, showtime_id),
    FOREIGN KEY (showtime_id, auditorium_id) REFERENCES showtimes (id, auditorium_id),
    FOREIGN KEY (seat_id, auditorium_id) REFERENCES seats (id, auditorium_id)
);
-- The anti-overbooking guarantee: one active claim per seat per showtime.
CREATE UNIQUE INDEX IF NOT EXISTS reservation_seats_active_key
    ON reservation_seats (showtime_id, seat_id) WHERE released_at IS NULL;
