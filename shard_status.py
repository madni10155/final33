"""Show how the data is spread over the shards. Handy for the viva demo.

    python shard_status.py

Prints: the shards, the shard key, how many chunks and documents each shard holds, and which
shard(s) answer two example queries (one that targets a single shard, one that has to ask all).
"""
import os
import sys

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

from pymongo import MongoClient
from pymongo.errors import PyMongoError

from shard_setup import COLLECTION, is_sharded_cluster

BAR = 40


def bars(counts):
    """Turn {shard: n} into aligned text lines with a small bar chart."""
    if not counts:
        return ["  (nothing)"]
    top = max(counts.values()) or 1
    width = max(len(k) for k in counts)
    return [f"  {k.ljust(width)}  {str(v).rjust(7)}  {'#' * max(1, round(v / top * BAR)) if v else ''}" for k, v in sorted(counts.items())]


def docs_per_shard(coll):
    """One $collStats row per shard, each with that shard's own document count."""
    rows = coll.aggregate([{"$collStats": {"storageStats": {}}}])
    return {r["shard"]: r["storageStats"]["count"] for r in rows}


def chunks_per_shard(client, ns):
    info = client.config.collections.find_one({"_id": ns})
    if not info:
        return {}
    match = {"uuid": info["uuid"]} if "uuid" in info else {"ns": ns}
    rows = client.config.chunks.aggregate([{"$match": match}, {"$group": {"_id": "$shard", "n": {"$sum": 1}}}])
    return {r["_id"]: r["n"] for r in rows}


def describe_plan(explain):
    """From a mongos explain: ('SINGLE_SHARD', ['shard1rs']) or ('SHARD_MERGE', ['shard1rs', 'shard2rs'])."""
    plan = explain.get("queryPlanner", {}).get("winningPlan", {})
    shards = [s["shardName"] for s in plan.get("shards", []) if "shardName" in s]
    if not shards and isinstance(explain.get("shards"), dict):
        shards = sorted(explain["shards"])
    return plan.get("stage", "?"), shards


def show_plan(coll, label, query):
    stage, shards = describe_plan(coll.find(query).explain())
    print(f"  {label}")
    print(f"      query  {query}")
    print(f"      plan   {stage}  ->  asks: {', '.join(shards) or '?'}")


def report(client, db_name):
    if not is_sharded_cluster(client):
        print("Not a sharded cluster (no mongos router). Nothing to report.")
        print("Local cluster: see sharding/README.md. Atlas M0 free clusters can't be sharded.")
        return False
    db = client[db_name]
    coll = db[COLLECTION]
    ns = f"{db_name}.{COLLECTION}"

    shards = client.admin.command("listShards")["shards"]
    print(f"SHARDS ({len(shards)})")
    for s in shards:
        print(f"  {s['_id']}  ->  {s['host']}")

    info = client.config.collections.find_one({"_id": ns})
    if not info or info.get("dropped"):
        print(f"\n{ns} is NOT sharded yet. Run: python shard_setup.py")
        return False
    print(f"\nSHARD KEY of {ns}:  {dict(info['key'])}")

    print("\nCHUNKS per shard (a chunk is a slice of the shard-key range)")
    print("\n".join(bars(chunks_per_shard(client, ns))))

    docs = docs_per_shard(coll)
    total = sum(docs.values())
    print(f"\nDOCUMENTS per shard ({total} rentals in total)")
    print("\n".join(bars(docs)))

    print("\nHOW QUERIES ARE ROUTED")
    vehicle = db.vehicles.find_one({}, sort=[("plate", 1)])
    if vehicle:
        show_plan(coll, f"Availability check for {vehicle['plate']} (what the app runs on every request)", {"vehicleId": vehicle["_id"], "status": "approved"})
    user = db.users.find_one({"role": "customer"})
    if user:
        show_plan(coll, "'My rentals' for one customer (no vehicleId, so every shard is asked)", {"userId": user["_id"]})
    return True


def main():
    client = MongoClient(os.getenv("MONGO_URI", "mongodb://localhost:27017"), serverSelectionTimeoutMS=8000)
    try:
        ok = report(client, os.getenv("DB_NAME", "vehicle_rental"))
    except PyMongoError as e:
        print(f"Could not read the cluster: {e}")
        ok = False
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
