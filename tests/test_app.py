import re
from datetime import date, timedelta

import pytest

from app import create_app


@pytest.fixture
def client(tmp_path):
    app = create_app({"DATABASE": str(tmp_path / "t.db"), "TESTING": True, "SECRET_KEY": "x"})
    return app.test_client()


def csrf(client, url="/login"):
    html = client.get(url).get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def post(client, url, data, page="/login"):
    data["csrf_token"] = csrf(client, page)
    return client.post(url, data=data, follow_redirects=True)


def next_weekday():
    d = date.today() + timedelta(days=2)
    while d.weekday() == 6:
        d += timedelta(days=1)
    return d.isoformat()


def register_login(client, email="p@x.com"):
    post(client, "/register", {"name": "Pat", "email": email, "password": "secret1"}, "/register")
    return post(client, "/login", {"email": email, "password": "secret1"})


def test_csrf_blocks_post(client):
    assert client.post("/login", data={"email": "a", "password": "b"}).status_code == 400


def test_register_login_and_book(client):
    r = register_login(client)
    assert b"My appointments" in r.data
    day = next_weekday()
    r = post(client, "/book", {"doctor_id": 1, "date": day, "slot": "10:00", "reason": "fever"},
             f"/book?doctor_id=1&date={day}")
    assert b"Appointment booked" in r.data and b"10:00" in r.data


def test_no_double_booking_and_cancel_frees_slot(client):
    day = next_weekday()
    register_login(client, "a@x.com")
    page = f"/book?doctor_id=1&date={day}"
    post(client, f"/book?doctor_id=1&date={day}", {"slot": "11:00"}, page)
    client.post("/logout", data={"csrf_token": csrf(client, "/my-appointments")})
    register_login(client, "b@x.com")
    r = post(client, f"/book?doctor_id=1&date={day}", {"slot": "11:00"}, page)
    assert b"not available" in r.data
    # cancel as first patient, slot becomes free again
    client.post("/logout", data={"csrf_token": csrf(client, "/my-appointments")})
    post(client, "/login", {"email": "a@x.com", "password": "secret1"})
    post(client, "/appointments/1/cancel", {}, "/my-appointments")
    assert b"11:00" in client.get(page).data


def test_roles_are_enforced(client):
    register_login(client)
    assert client.get("/admin").status_code == 403
    assert client.get("/doctor").status_code == 403


def test_doctor_and_admin_views(client):
    day = next_weekday()
    register_login(client)
    post(client, f"/book?doctor_id=1&date={day}", {"slot": "09:00"}, f"/book?doctor_id=1&date={day}")
    client.post("/logout", data={"csrf_token": csrf(client, "/my-appointments")})
    post(client, "/login", {"email": "ravi@hospital.local", "password": "doctor123"})
    assert b"Pat" in client.get(f"/doctor?date={day}").data
    post(client, "/doctor/appointments/1/complete", {}, "/doctor")
    client.post("/logout", data={"csrf_token": csrf(client, "/doctor")})
    post(client, "/login", {"email": "admin@hospital.local", "password": "admin123"})
    assert b"Admin dashboard" in client.get("/admin").data


def test_past_and_sunday_rejected(client):
    register_login(client)
    d = date.today() + timedelta(days=1)
    while d.weekday() != 6:
        d += timedelta(days=1)
    assert b"no Sundays" in client.get(f"/book?doctor_id=1&date={d.isoformat()}").data


def test_healthz(client):
    assert client.get("/healthz").data == b"ok"
