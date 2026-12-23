"""SQL shared by more than one router."""

MOVIE_SELECT = """
SELECT m.id, m.title, m.description, m.duration_minutes,
       CASE WHEN m.poster_filename IS NOT NULL
            THEN '/posters/' || m.poster_filename END AS poster_url,
       ARRAY(SELECT g.name FROM movie_genres mg JOIN genres g ON g.id = mg.genre_id
             WHERE mg.movie_id = m.id ORDER BY g.name) AS genres
FROM movies m
"""

# A genre filter that is a no-op when the parameter is NULL.
GENRE_FILTER = """
(%(genre)s::text IS NULL OR EXISTS (
    SELECT 1 FROM movie_genres mg JOIN genres g ON g.id = mg.genre_id
    WHERE mg.movie_id = m.id AND lower(g.name) = lower(%(genre)s::text)))
"""

RESERVATION_SELECT = """
SELECT r.id, r.status, r.total_minor, r.created_at, r.cancelled_at, r.cancelled_by,
       r.user_id, u.email AS user_email,
       s.id AS showtime_id, s.starts_at, m.id AS movie_id, m.title AS movie_title,
       a.name AS auditorium,
       ARRAY(SELECT st.row_label || st.seat_number
             FROM reservation_seats rs JOIN seats st ON st.id = rs.seat_id
             WHERE rs.reservation_id = r.id
             ORDER BY st.row_label, st.seat_number) AS seats
FROM reservations r
JOIN users u ON u.id = r.user_id
JOIN showtimes s ON s.id = r.showtime_id
JOIN movies m ON m.id = s.movie_id
JOIN auditoriums a ON a.id = s.auditorium_id
"""
