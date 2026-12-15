import os
import sys
from datetime import timedelta

import mongomock
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from app import create_app, today  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402


def d(offset):
    return (today() + timedelta(days=offset)).strftime("%Y-%m-%d")


@pytest.fixture()
def app():
    db = mongomock.MongoClient().db
    app = create_app(db)
    db.users.insert_one(
        {"name": "Admin", "email": "admin@t.pk", "passwordHash": generate_password_hash("admin123"), "role": "admin"}
    )
    return app


def login(app, email, password):
    c = app.test_client()
    r = c.post("/api/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.get_json()
    return c


def new_customer(app, name="Ali", email="ali@t.pk"):
    c = app.test_client()
    r = c.post("/api/register", json={"name": name, "email": email, "password": "secret1"})
    assert r.status_code == 201
    return c


def add_vehicle(admin, plate="TST-001", rate=1000):
    r = admin.post(
        "/api/vehicles",
        json={"make": "Toyota", "model": "Corolla", "year": 2022, "type": "Sedan", "plate": plate, "dailyRate": rate},
    )
    assert r.status_code == 201, r.get_json()
    return r.get_json()["id"]


def test_auth_and_roles(app):
    c = app.test_client()
    assert c.get("/api/vehicles").status_code == 401
    assert c.post("/api/login", json={"email": "admin@t.pk", "password": "nope"}).status_code == 401
    cust = new_customer(app)
    assert cust.get("/api/me").get_json()["role"] == "customer"
    # customers can't use admin routes
    assert cust.post("/api/vehicles", json={}).status_code == 403
    assert cust.get("/api/stats").status_code == 403
    # duplicate email
    assert app.test_client().post(
        "/api/register", json={"name": "X", "email": "ali@t.pk", "password": "secret1"}
    ).status_code == 409
    # registering can't create an admin
    c2 = app.test_client()
    r = c2.post("/api/register", json={"name": "H", "email": "h@t.pk", "password": "secret1", "role": "admin"})
    assert r.get_json()["role"] == "customer"


def test_vehicle_crud_and_validation(app):
    admin = login(app, "admin@t.pk", "admin123")
    vid = add_vehicle(admin)
    assert admin.post(
        "/api/vehicles",
        json={"make": "A", "model": "B", "year": 2020, "type": "Sedan", "plate": "tst-001", "dailyRate": 1},
    ).status_code == 409  # plate is unique, case-insensitive
    assert admin.post(
        "/api/vehicles", json={"make": "A", "model": "B", "year": 2020, "type": "Boat", "plate": "X-1", "dailyRate": 1}
    ).status_code == 400
    assert admin.put(f"/api/vehicles/{vid}", json={"dailyRate": 1200}).get_json()["dailyRate"] == 1200
    assert admin.put(f"/api/vehicles/{vid}", json={"status": "maintenance"}).get_json()["status"] == "maintenance"
    assert admin.get("/api/vehicles?q=corol").get_json()[0]["id"] == vid
    assert admin.delete(f"/api/vehicles/{vid}").status_code == 200
    assert admin.delete(f"/api/vehicles/{vid}").status_code == 404


def test_overlap_rule(app):
    admin = login(app, "admin@t.pk", "admin123")
    vid = add_vehicle(admin)
    ali = new_customer(app)
    bob = new_customer(app, "Bob", "bob@t.pk")

    r = ali.post("/api/rentals", json={"vehicleId": vid, "startDate": d(5), "endDate": d(7)})
    assert r.status_code == 201
    rid = r.get_json()["id"]
    assert r.get_json()["days"] == 3 and r.get_json()["totalCost"] == 3000

    # pending requests do NOT block others
    r2 = bob.post("/api/rentals", json={"vehicleId": vid, "startDate": d(6), "endDate": d(9)})
    assert r2.status_code == 201
    rid2 = r2.get_json()["id"]

    assert admin.post(f"/api/rentals/{rid}/approve").status_code == 200

    # now approved dates block new requests: overlap, touching edges, containing
    for s, e in [(5, 7), (7, 9), (3, 5), (4, 8), (6, 6)]:
        resp = bob.post("/api/rentals", json={"vehicleId": vid, "startDate": d(s), "endDate": d(e)})
        assert resp.status_code == 409, (s, e)
    # approving the earlier clashing pending request must now fail
    assert admin.post(f"/api/rentals/{rid2}/approve").status_code == 409
    assert admin.post(f"/api/rentals/{rid2}/reject", json={"reason": "Taken"}).status_code == 200

    # adjacent days are fine
    assert bob.post("/api/rentals", json={"vehicleId": vid, "startDate": d(8), "endDate": d(9)}).status_code == 201
    assert bob.post("/api/rentals", json={"vehicleId": vid, "startDate": d(2), "endDate": d(4)}).status_code == 201

    # date search hides the booked vehicle
    assert ali.get(f"/api/vehicles?from={d(6)}&to={d(6)}").get_json() == []
    assert len(ali.get(f"/api/vehicles?from={d(20)}&to={d(21)}").get_json()) == 1
    assert ali.get(f"/api/vehicles/{vid}/bookings").get_json()[0]["startDate"] == d(5)


def test_request_validation(app):
    admin = login(app, "admin@t.pk", "admin123")
    vid = add_vehicle(admin)
    ali = new_customer(app)
    post = lambda s, e, v=vid: ali.post("/api/rentals", json={"vehicleId": v, "startDate": s, "endDate": e})  # noqa: E731
    assert post(d(-1), d(2)).status_code == 400  # past
    assert post(d(5), d(3)).status_code == 400  # end before start
    assert post("garbage", d(3)).status_code == 400
    assert post(d(1), d(200)).status_code == 400  # too long
    assert post(d(1), d(2), "notanid").status_code == 400
    assert post(d(1), d(1)).status_code == 201  # same-day rental = 1 day
    assert post(d(1), d(1)).status_code == 409  # duplicate pending
    assert admin.post("/api/rentals", json={"vehicleId": vid, "startDate": d(1), "endDate": d(2)}).status_code == 403
    admin.put(f"/api/vehicles/{vid}", json={"status": "maintenance"})
    assert post(d(10), d(11)).status_code == 409


def test_return_with_late_fee_and_stats(app):
    admin = login(app, "admin@t.pk", "admin123")
    vid = add_vehicle(admin, rate=2000)
    ali = new_customer(app)
    # start today so it's "rented now"
    rid = ali.post("/api/rentals", json={"vehicleId": vid, "startDate": d(0), "endDate": d(2)}).get_json()["id"]
    assert admin.post(f"/api/rentals/{rid}/return").status_code == 409  # not approved yet
    admin.post(f"/api/rentals/{rid}/approve")
    assert admin.get("/api/vehicles").get_json()[0]["rentedNow"] is True
    assert admin.get("/api/stats").get_json()["rentedNow"] == 1
    assert admin.delete(f"/api/vehicles/{vid}").status_code == 409  # has approved rental

    r = admin.post(f"/api/rentals/{rid}/return", json={"returnedAt": d(4), "conditionNotes": "Scratch on door"})
    body = r.get_json()
    assert r.status_code == 200 and body["status"] == "returned"
    assert body["return"]["lateDays"] == 2
    assert body["return"]["lateFee"] == 6000  # 2 days * 2000 * 1.5
    assert admin.post(f"/api/rentals/{rid}/return").status_code == 409  # only once

    s = admin.get("/api/stats").get_json()
    assert s["rentedNow"] == 0 and s["revenue"] == 3 * 2000 + 6000
    assert len(admin.get("/api/returns").get_json()) == 1
    assert admin.delete(f"/api/vehicles/{vid}").status_code == 200


def test_customer_scope_and_cancel(app):
    admin = login(app, "admin@t.pk", "admin123")
    vid = add_vehicle(admin)
    ali, bob = new_customer(app), new_customer(app, "Bob", "bob@t.pk")
    rid = ali.post("/api/rentals", json={"vehicleId": vid, "startDate": d(3), "endDate": d(4)}).get_json()["id"]
    assert len(ali.get("/api/rentals").get_json()) == 1
    assert bob.get("/api/rentals").get_json() == []
    assert len(admin.get("/api/rentals").get_json()) == 1
    assert bob.post(f"/api/rentals/{rid}/cancel").status_code == 403
    assert ali.post(f"/api/rentals/{rid}/approve").status_code == 403
    assert ali.post(f"/api/rentals/{rid}/cancel").status_code == 200
    assert ali.post(f"/api/rentals/{rid}/cancel").status_code == 409
    assert admin.get("/api/rentals?status=cancelled").get_json()[0]["id"] == rid
