"""Turn on sharding for the `rentals` collection.

Needs a sharded MongoDB cluster (see sharding/README.md). Start the cluster, point MONGO_URI in
.env at it, then run:

    python shard_setup.py

It does three things, and is safe to run again:
  1. enableSharding         -> allows the vehicle_rental database to be spread over shards
  2. create a hashed index  -> on rentals.vehicleId, the shard key
  3. shardCollection        -> splits rentals into chunks and hands them out to the shards

Run it BEFORE loading lots of data (seed_bulk.py): on an empty collection MongoDB can create the
chunks up front, so the data is spread over the shards from the very first insert.
"""
import os
import sys

try:  # optional: reads MONGO_URI from the .env file
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

from pymongo import MongoClient
from pymongo.errors import PyMongoError

COLLECTION = "rentals"
SHARD_KEY = {"vehicleId": "hashed"}  # hashed = spread evenly; every booking of one vehicle stays together
INITIAL_CHUNKS = 4  # 2 chunks per shard to start with (only used when the collection is empty)


def is_sharded_cluster(client):
    """A sharded cluster is reached through a `mongos` router, which answers hello with msg=isdbgrid."""
    return client.admin.command("hello").get("msg") == "isdbgrid"


def setup(client, db_name, log=print):
    """Shard the rentals collection. Returns True when it ends up sharded, False when it can't be."""
    if not is_sharded_cluster(client):
        log("This MONGO_URI is not a sharded cluster, so sharding can't be turned on.")
        log("  - MongoDB Atlas free clusters (M0) can't be sharded; sharding starts at the paid M30 tier.")
        log("  - Use the local cluster instead: see sharding/README.md, then set MONGO_URI=mongodb://localhost:27017")
        return False

    shards = client.admin.command("listShards")["shards"]
    names = ", ".join(s["_id"] for s in shards)
    log(f"Connected to a sharded cluster with {len(shards)} shard(s): {names}")
    if len(shards) != 2:
        log("  warning: this project is designed for exactly 2 shards (the sharding/ cluster has 2)")

    ns = f"{db_name}.{COLLECTION}"
    client.admin.command("enableSharding", db_name)
    log(f"1. sharding enabled for database '{db_name}'")

    existing = client.config.collections.find_one({"_id": ns})
    if existing and not existing.get("dropped"):
        log(f"2. {ns} is already sharded on {dict(existing['key'])}. Nothing more to do.")
        return True

    coll = client[db_name][COLLECTION]
    coll.create_index(list(SHARD_KEY.items()))
    log(f"2. hashed index created on {COLLECTION}.vehicleId")

    options = {}
    if coll.estimated_document_count() == 0:
        options["numInitialChunks"] = INITIAL_CHUNKS
    client.admin.command("shardCollection", ns, key=SHARD_KEY, **options)
    log(f"3. {ns} is now sharded on {SHARD_KEY}")
    if options:
        log(f"   created {INITIAL_CHUNKS} empty chunks up front, spread over the shards")
    else:
        log("   the collection already had data; the balancer will now move chunks between shards")
    log("Next: python seed.py, then python seed_bulk.py, then python shard_status.py")
    return True


def main():
    uri = os.getenv("MONGO_URI", "mongodb://localhost:27017")
    db_name = os.getenv("DB_NAME", "vehicle_rental")
    client = MongoClient(uri, serverSelectionTimeoutMS=8000)
    try:
        ok = setup(client, db_name)
    except PyMongoError as e:
        print(f"Could not finish: {e}")
        print("Is the cluster running? (docker compose ps, inside the sharding folder)")
        ok = False
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
