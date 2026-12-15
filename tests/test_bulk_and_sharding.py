import os
import sys
from datetime import timedelta
from unittest.mock import MagicMock

import mongomock
import pytest
from werkzeug.security import generate_password_hash

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import seed_bulk  # noqa: E402
import shard_setup  # noqa: E402
import shard_status  # noqa: E402
from app import create_app, today  # noqa: E402

QUIET = lambda *a, **k: None  # noqa: E731


@pytest.fixture()
def db():
    db = mongomock.MongoClient().db
    create_app(db)  # creates the indexes
    db.users.insert_one(
        {"name": "Admin", "email": "admin@t.pk", "passwordHash": generate_password_hash("admin123"), "role": "admin"}
    )
    return db


# --------------------------------------------------------------- bulk data
def test_bulk_data_follows_the_rules(db):
    res = seed_bulk.generate(db, vehicles=15, customers=20, rentals=400, seed=1, log=QUIET)
    assert res["vehicles"] == 15 and res["customers"] == 20
    assert res["rentals"] >= 380  # a few attempts may be skipped when a vehicle is full
    # every kind of status shows up
    for status in ("returned", "approved", "pending", "rejected", "cancelled"):
        assert res["byStatus"].get(status, 0) > 0, status
    assert db.returns.count_documents({}) == res["byStatus"]["returned"]
    # no overlaps, return records match, money adds up
    assert seed_bulk.check(db, log=QUIET) == []


def test_bulk_data_has_current_and_overdue_and_late_fees(db):
    seed_bulk.generate(db, vehicles=20, customers=20, rentals=1200, seed=3, log=QUIET)
    t = today()
    assert db.rentals.count_documents({"status": "approved", "startDate": {"$lte": t}, "endDate": {"$gte": t}}) > 0
    assert db.rentals.count_documents({"status": "approved", "endDate": {"$lt": t}}) > 0  # overdue
    assert db.returns.count_documents({"lateDays": {"$gt": 0}}) > 0
    late = db.returns.find_one({"lateDays": {"$gt": 0}})
    rental = db.rentals.find_one({"_id": late["rentalId"]})
    rate = db.vehicles.find_one({"_id": rental["vehicleId"]})["dailyRate"]
    assert late["lateFee"] == int(round(late["lateDays"] * rate * 1.5))
    # maintenance vehicles only have past rentals
    for v in db.vehicles.find({"status": "maintenance"}):
        for r in db.rentals.find({"vehicleId": v["_id"], "status": {"$in": ["approved", "pending"]}}):
            assert r["endDate"] < t or r["seedBatch"] != "bulk"


def test_running_twice_never_creates_clashes_and_purge_cleans_up(db):
    db.vehicles.insert_one(
        {"make": "Toyota", "model": "Mine", "year": 2020, "type": "Sedan", "plate": "MINE-1", "dailyRate": 1000, "status": "available"}
    )
    seed_bulk.generate(db, vehicles=5, customers=8, rentals=300, seed=1, log=QUIET)
    seed_bulk.generate(db, vehicles=5, customers=8, rentals=300, seed=2, log=QUIET)
    assert seed_bulk.check(db, log=QUIET) == []
    assert db.vehicles.count_documents({}) == 11
    assert len({u["email"] for u in db.users.find()}) == db.users.count_documents({})  # emails unique
    seed_bulk.purge(db, log=QUIET)
    assert db.vehicles.count_documents({}) == 1 and db.vehicles.find_one()["plate"] == "MINE-1"
    assert db.users.count_documents({}) == 1  # just the admin
    assert db.rentals.count_documents({}) == 0 and db.returns.count_documents({}) == 0


def test_check_catches_a_planted_overlap(db):
    seed_bulk.generate(db, vehicles=3, customers=3, rentals=40, seed=5, log=QUIET)
    r = db.rentals.find_one({"status": "approved"})
    db.rentals.insert_one({**{k: v for k, v in r.items() if k != "_id"}})  # same vehicle, same dates
    assert any("overlap" in p for p in seed_bulk.check(db, log=QUIET))


def test_app_works_on_top_of_bulk_data(db):
    seed_bulk.generate(db, vehicles=10, customers=15, rentals=500, seed=7, log=QUIET)
    app = create_app(db)
    admin = app.test_client()
    assert admin.post("/api/login", json={"email": "admin@t.pk", "password": "admin123"}).status_code == 200
    stats = admin.get("/api/stats").get_json()
    assert stats["totalVehicles"] == 10 and stats["customers"] == 15 and stats["revenue"] > 0
    assert len(admin.get("/api/rentals").get_json()) == db.rentals.count_documents({})
    assert len(admin.get("/api/returns").get_json()) == db.returns.count_documents({})
    # a bulk customer logs in with the shared demo password and sees only their own rentals
    some = db.rentals.find_one({"status": "returned"})
    cust = db.users.find_one({"_id": some["userId"]})
    c = app.test_client()
    assert c.post("/api/login", json={"email": cust["email"], "password": "customer123"}).status_code == 200
    mine = c.get("/api/rentals").get_json()
    assert mine and all(r["userId"] == str(cust["_id"]) for r in mine)
    # the overlap rule still protects an approved booking made by the generator
    booked = db.rentals.find_one({"status": "approved", "startDate": {"$gt": today()}})
    if booked:
        resp = c.post(
            "/api/rentals",
            json={
                "vehicleId": str(booked["vehicleId"]),
                "startDate": booked["startDate"].strftime("%Y-%m-%d"),
                "endDate": booked["endDate"].strftime("%Y-%m-%d"),
            },
        )
        assert resp.status_code == 409


# ---------------------------------------------------------- sharding scripts
def fake_client(msg="isdbgrid", shards=("shard1rs", "shard2rs"), sharded_already=False, empty=True):
    client = MagicMock()
    client.admin.command.side_effect = lambda name, *a, **k: (
        {"msg": msg} if name == "hello" else {"shards": [{"_id": s, "host": f"{s}/x:1"} for s in shards]} if name == "listShards" else {"ok": 1}
    )
    client.config.collections.find_one.return_value = {"_id": "vehicle_rental.rentals", "key": {"vehicleId": "hashed"}} if sharded_already else None
    coll = client["vehicle_rental"]["rentals"]
    coll.estimated_document_count.return_value = 0 if empty else 500
    return client, coll


def commands(client):
    return [c for c in client.admin.command.call_args_list]


def test_shard_setup_refuses_a_plain_server():
    client, _ = fake_client(msg=None)
    out = []
    assert shard_setup.setup(client, "vehicle_rental", log=out.append) is False
    assert any("M0" in line for line in out)  # tells the user why Atlas free tier can't do it
    assert not any(c.args[0] in ("enableSharding", "shardCollection") for c in commands(client))


def test_shard_setup_issues_the_right_commands_in_order():
    client, coll = fake_client()
    assert shard_setup.setup(client, "vehicle_rental", log=QUIET) is True
    names = [c.args[0] for c in commands(client)]
    assert names == ["hello", "listShards", "enableSharding", "shardCollection"]
    coll.create_index.assert_called_once_with([("vehicleId", "hashed")])
    shard_call = commands(client)[-1]
    assert shard_call.args[1] == "vehicle_rental.rentals"
    assert shard_call.kwargs["key"] == {"vehicleId": "hashed"}
    assert shard_call.kwargs["numInitialChunks"] == shard_setup.INITIAL_CHUNKS  # empty -> pre-split


def test_shard_setup_skips_pre_split_when_data_exists_and_is_repeatable():
    client, coll = fake_client(empty=False)
    shard_setup.setup(client, "vehicle_rental", log=QUIET)
    assert "numInitialChunks" not in commands(client)[-1].kwargs
    # second run: already sharded -> no shardCollection, no index work
    client2, coll2 = fake_client(sharded_already=True)
    assert shard_setup.setup(client2, "vehicle_rental", log=QUIET) is True
    assert "shardCollection" not in [c.args[0] for c in commands(client2)]
    coll2.create_index.assert_not_called()


def test_shard_status_helpers():
    single = {"queryPlanner": {"winningPlan": {"stage": "SINGLE_SHARD", "shards": [{"shardName": "shard2rs"}]}}}
    merge = {"queryPlanner": {"winningPlan": {"stage": "SHARD_MERGE", "shards": [{"shardName": "shard1rs"}, {"shardName": "shard2rs"}]}}}
    assert shard_status.describe_plan(single) == ("SINGLE_SHARD", ["shard2rs"])
    assert shard_status.describe_plan(merge) == ("SHARD_MERGE", ["shard1rs", "shard2rs"])
    lines = shard_status.bars({"shard1rs": 700, "shard2rs": 350})
    assert len(lines) == 2 and lines[0].count("#") > lines[1].count("#") > 0
    # not a sharded cluster -> clear message, False
    client, _ = fake_client(msg=None)
    assert shard_status.report(client, "vehicle_rental") is False


def test_hashed_shard_key_field_is_on_every_rental(db):
    """Sharding needs the shard key (vehicleId) present in every rentals document."""
    seed_bulk.generate(db, vehicles=6, customers=6, rentals=150, seed=9, log=QUIET)
    assert db.rentals.count_documents({"vehicleId": {"$exists": True, "$ne": None}}) == db.rentals.count_documents({})
