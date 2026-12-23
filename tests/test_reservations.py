from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import httpx


def book(api, who, world, seats, expect=201):
    return api.post("/reservations", who, {"showtime_id": world["show"]["id"], "seat_ids": seats}, expect)


def race(api, requests):
    """Fire all booking requests at the same moment, each on its own connection."""
    barrier = Barrier(len(requests))

    def send(request):
        headers, body = request
        with httpx.Client(base_url=api.base_url, timeout=30) as client:
            barrier.wait()
            return client.post("/reservations", headers=headers, json=body).status_code

    with ThreadPoolExecutor(len(requests)) as executor:
        return list(executor.map(send, requests))


def active_seats(api):
    return api.db.execute("SELECT count(*) FROM reservation_seats WHERE released_at IS NULL").fetchone()[0]


def test_thirty_users_race_for_one_seat(api, world):
    users = [api.user(f"u{i}@example.com") for i in range(30)]
    body = {"showtime_id": world["show"]["id"], "seat_ids": [world["seats"][0]]}
    codes = race(api, [(u, body) for u in users])
    assert sorted(codes) == [201] + [409] * 29
    assert active_seats(api) == 1
    # Losers leave no empty reservation behind.
    assert api.db.execute("SELECT count(*) FROM reservations").fetchone()[0] == 1


def test_overlapping_requests_in_opposite_order_do_not_deadlock(api, world):
    seats = world["seats"][:6]
    requests = [
        (world["alice" if i % 2 else "bob"],
         {"showtime_id": world["show"]["id"], "seat_ids": seats if i % 2 else seats[::-1]})
        for i in range(20)
    ]
    codes = race(api, requests)
    assert sorted(codes) == [201] + [409] * 19
    assert active_seats(api) == 6


def test_partial_conflict_books_nothing(api, world):
    s = world["seats"]
    book(api, world["alice"], world, [s[1]])
    book(api, world["bob"], world, [s[0], s[1]], expect=409)
    assert active_seats(api) == 1
    book(api, world["bob"], world, [s[0]])


def test_cancel_frees_seats_and_keeps_history(api, world):
    seat = world["seats"][0]
    reservation = book(api, world["alice"], world, [seat])
    assert reservation["total_minor"] == 20000 and reservation["seats"] == ["A1"]

    url = f"/reservations/{reservation['id']}"
    assert api.http.delete(url, headers=world["bob"]).status_code == 404
    assert api.http.delete(url, headers=world["alice"]).status_code == 200
    assert api.http.delete(url, headers=world["alice"]).status_code == 409
    book(api, world["bob"], world, [seat])

    mine = api.http.get("/reservations/me", headers=world["alice"]).json()
    assert [(r["status"], r["seats"]) for r in mine] == [("cancelled", ["A1"])]


def test_started_show_cannot_be_booked_or_cancelled(api, world):
    reservation = book(api, world["alice"], world, [world["seats"][0]])
    api.db.execute("UPDATE showtimes SET starts_at = now() - interval '1 minute'")
    book(api, world["bob"], world, [world["seats"][1]], expect=409)
    response = api.http.delete(f"/reservations/{reservation['id']}", headers=world["alice"])
    assert response.status_code == 409


def test_seat_validation(api, world):
    other = api.post("/admin/auditoriums", world["admin"], {"name": "Two", "rows": 1, "seats_per_row": 1})
    foreign = api.db.execute("SELECT id FROM seats WHERE auditorium_id = %s", [other["id"]]).fetchone()[0]
    book(api, world["alice"], world, [foreign], expect=422)
    book(api, world["alice"], world, [world["seats"][0]] * 2, expect=422)
    book(api, world["alice"], world, world["seats"][:9], expect=422)
    book(api, world["alice"], world, [], expect=422)
    assert active_seats(api) == 0


def test_cancelling_a_show_cancels_its_reservations(api, world):
    book(api, world["alice"], world, world["seats"][:2])
    response = api.http.delete(f"/admin/showtimes/{world['show']['id']}", headers=world["admin"])
    assert response.json()["cancelled_reservations"] == 1
    mine = api.http.get("/reservations/me", headers=world["alice"]).json()
    assert (mine[0]["status"], mine[0]["cancelled_by"]) == ("cancelled", "theater")
    assert active_seats(api) == 0
    book(api, world["bob"], world, [world["seats"][3]], expect=404)
