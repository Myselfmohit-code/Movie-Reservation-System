from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from conftest import PASSWORD, future

IST = ZoneInfo("Asia/Kolkata")


def show_body(world, starts_at, price=20000):
    return {"movie_id": world["movie"]["id"], "auditorium_id": world["hall"]["id"],
            "starts_at": starts_at, "price_minor": price}


def test_signup_login_and_roles(api, world):
    creds = {"email": "New@Example.com", "password": PASSWORD}
    user = api.post("/auth/signup", {}, {**creds, "role": "admin"})
    assert user["role"] == "user"
    api.post("/auth/signup", {}, {**creds, "email": "new@example.com"}, expect=409)
    api.post("/auth/login", {}, {**creds, "password": "wrong-password"}, expect=401)
    token = api.post("/auth/login", {}, creds, expect=200)["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    assert api.http.get("/admin/users", headers=headers).status_code == 403
    assert api.http.get("/admin/users").status_code == 401
    assert api.http.get("/auth/me", headers={"Authorization": "Bearer junk"}).status_code == 401
    api.post(f"/admin/users/{user['id']}/promote", headers, None, expect=403)
    api.post(f"/admin/users/{user['id']}/promote", world["admin"], None, expect=200)
    # The same token gains access, because the role is read from the database.
    assert api.http.get("/admin/users", headers=headers).status_code == 200


def test_every_admin_route_rejects_regular_users(api, world):
    paths = api.http.get("/openapi.json").json()["paths"]
    checked = 0
    for path, operations in paths.items():
        if not path.startswith("/admin"):
            continue
        url = path.replace("{user_id}", "1").replace("{movie_id}", "1").replace("{showtime_id}", "1")
        for method in operations:
            assert api.http.request(method, url).status_code == 401, (method, path)
            assert api.http.request(method, url, headers=world["alice"]).status_code == 403, (method, path)
            checked += 1
    assert checked >= 14


def test_showtimes_cannot_overlap(api, world):
    start = datetime.fromisoformat(world["show"]["starts_at"])
    end = datetime.fromisoformat(world["show"]["ends_at"])
    assert end - start == timedelta(minutes=135)  # film + cleaning
    admin = world["admin"]
    api.post("/admin/showtimes", admin, show_body(world, (start + timedelta(minutes=60)).isoformat()), expect=409)
    api.post("/admin/showtimes", admin, show_body(world, (start - timedelta(minutes=60)).isoformat()), expect=409)
    second = api.post("/admin/showtimes", admin, show_body(world, end.isoformat()))  # back to back is fine

    # Rescheduling is held to the same rule.
    response = api.http.patch(f"/admin/showtimes/{second['id']}", headers=admin,
                              json={"starts_at": start.isoformat()})
    assert response.status_code == 409
    api.post("/admin/showtimes", admin, show_body(world, future(days=-1)), expect=422)
    api.post("/admin/showtimes", admin, show_body(world, "2027-06-01T10:00:00"), expect=422)  # no timezone


def test_booked_show_cannot_move_and_price_is_snapshotted(api, world):
    api.post("/reservations", world["alice"], {"showtime_id": world["show"]["id"], "seat_ids": world["seats"][:1]})
    url = f"/admin/showtimes/{world['show']['id']}"
    assert api.http.patch(url, headers=world["admin"], json={"starts_at": future(5)}).status_code == 409
    assert api.http.patch(url, headers=world["admin"], json={"price_minor": 99900}).status_code == 200
    mine = api.http.get("/reservations/me", headers=world["alice"]).json()
    assert mine[0]["total_minor"] == 20000


def test_movie_delete_and_duration_rules(api, world):
    admin, url = world["admin"], f"/admin/movies/{world['movie']['id']}"
    assert api.http.delete(url, headers=admin).status_code == 409
    assert api.http.patch(url, headers=admin, json={"duration_minutes": 200}).status_code == 409
    assert api.http.patch(url, headers=admin, json={"title": None}).status_code == 422
    assert api.http.patch(url, headers=admin, json={"title": "Renamed"}).json()["title"] == "Renamed"
    api.http.delete(f"/admin/showtimes/{world['show']['id']}", headers=admin)
    assert api.http.delete(url, headers=admin).status_code == 204
    assert api.http.get("/movies").json() == []


def test_schedule_uses_cinema_dates(api, world):
    day = (datetime.now(IST) + timedelta(days=10)).date()
    # 00:30 in India is still the previous day in UTC.
    api.post("/admin/showtimes", world["admin"], show_body(world, f"{day}T00:30:00+05:30"))
    result = api.http.get("/schedule", params={"date": str(day)}).json()
    assert [len(m["showtimes"]) for m in result["movies"]] == [1]
    assert result["movies"][0]["showtimes"][0]["available_seats"] == 10
    assert result["movies"][0]["genres"] == ["Drama"]
    previous = api.http.get("/schedule", params={"date": str(day - timedelta(days=1))}).json()
    assert previous["movies"] == []
    assert api.http.get("/schedule", params={"date": str(day), "genre": "horror"}).json()["movies"] == []


def test_reports(api, world):
    admin, show, seats = world["admin"], world["show"], world["seats"]
    api.post("/admin/showtimes", admin, show_body(world, future(days=3), price=30000))
    api.post("/reservations", world["alice"], {"showtime_id": show["id"], "seat_ids": seats[:3]})
    cancelled = api.post("/reservations", world["bob"], {"showtime_id": show["id"], "seat_ids": seats[3:5]})
    api.http.delete(f"/reservations/{cancelled['id']}", headers=world["bob"])

    today = datetime.now(IST).date()
    params = {"date_from": str(today), "date_to": str(today + timedelta(days=30))}
    report = api.http.get("/admin/reports/movies", headers=admin, params=params).json()
    assert report["totals"] == {"showtimes": 2, "capacity": 20, "reserved": 3,
                                "revenue_minor": 60000, "occupancy_pct": 15.0}
    assert report["movies"][0]["revenue_minor"] == 60000

    rows = api.http.get("/admin/reports/showtimes", headers=admin, params=params).json()
    assert [(r["reserved"], r["occupancy_pct"]) for r in rows] == [(3, 30.0), (0, 0.0)]

    empty = {"date_from": "2090-01-01", "date_to": "2090-01-02"}
    assert api.http.get("/admin/reports/movies", headers=admin, params=empty).json()["totals"]["revenue_minor"] == 0

    listed = api.http.get("/admin/reservations", headers=admin, params={"status": "cancelled"}).json()
    assert [r["user_email"] for r in listed] == ["bob@example.com"]


def test_poster_upload(api, world):
    url = f"/admin/movies/{world['movie']['id']}/poster"

    def put(content):
        return api.http.put(url, headers=world["admin"], files={"file": ("x.png", content, "image/png")})

    assert put(b"<script>alert(1)</script>").status_code == 415
    assert put(b"\x89PNG\r\n\x1a\n" + b"0" * (5 * 1024 * 1024)).status_code == 413
    image = b"\x89PNG\r\n\x1a\nfake-image-body"
    poster_url = put(image).json()["poster_url"]
    assert api.http.get(poster_url).content == image
    assert put(image).status_code == 200
    assert api.http.get(poster_url).status_code == 404  # the old file is removed


def test_unstorable_text_is_a_client_error(api, world):
    assert api.http.get("/movies", params={"genre": "a\x00b"}).status_code == 422
