"""Add lots of realistic records, so the system behaves like a real rental business.

    python seed_bulk.py                    # 40 vehicles, 60 customers, about 1500 rentals
    python seed_bulk.py --rentals 5000     # a bigger load (nice for the sharding demo)
    python seed_bulk.py --check            # check the data follows the business rules
    python seed_bulk.py --purge            # remove everything this script added

Run `python seed.py` first (it creates the admin account). Everything made here is tagged
seedBatch="bulk", so --purge only removes its own records and never touches yours.
Running it again adds MORE records (different plates and emails each time).

The generated rentals obey the same rules as the app:
  * approved rentals of one vehicle never overlap (dates are inclusive whole days)
  * pending requests don't overlap anything else on that vehicle either, to keep the data tidy
  * past rentals are "returned" and have a return record, with a late fee when returned late:
        lateDays x dailyRate x 1.5
  * a few past rentals are still "approved" (not returned yet) so the Overdue counter has data
  * vehicles in maintenance only get past rentals
"""
import argparse
import random
from collections import defaultdict
from datetime import timedelta

from bson import ObjectId
from werkzeug.security import generate_password_hash

from app import LATE_FEE_MULTIPLIER, create_app, now_utc, today

TAG = "bulk"
CUSTOMER_PASSWORD = "customer123"

FIRST = [
    "Ali", "Ahmed", "Hassan", "Hussain", "Usman", "Bilal", "Hamza", "Zain", "Fahad", "Imran",
    "Kamran", "Salman", "Faisal", "Asad", "Talha", "Saad", "Umar", "Daniyal", "Shahzaib", "Waqas",
    "Ayesha", "Fatima", "Zainab", "Maryam", "Hira", "Sana", "Noor", "Iqra", "Mehwish", "Areeba",
    "Rabia", "Komal", "Laiba", "Hina", "Sidra", "Amna", "Nimra", "Saba", "Anam", "Khadija",
]
LAST = [
    "Khan", "Ahmed", "Ali", "Malik", "Sheikh", "Butt", "Raza", "Qureshi", "Siddiqui", "Chaudhry",
    "Mirza", "Baig", "Hashmi", "Farooqi", "Ansari", "Javed", "Iqbal", "Rehman", "Abbasi", "Gilani",
    "Bukhari", "Niazi", "Cheema", "Awan", "Lodhi", "Memon", "Shah", "Rana", "Zaidi", "Hussain",
]

# make, model, type, usual daily rate in PKR
CATALOG = [
    ("Suzuki", "Alto", "Hatchback", 5000), ("Suzuki", "Cultus", "Hatchback", 6000),
    ("Suzuki", "Wagon R", "Hatchback", 5500), ("Suzuki", "Swift", "Hatchback", 7500),
    ("Toyota", "Vitz", "Hatchback", 6500), ("Toyota", "Aqua", "Hatchback", 8000),
    ("Toyota", "Passo", "Hatchback", 5500), ("KIA", "Picanto", "Hatchback", 6000),
    ("Toyota", "Corolla", "Sedan", 9000), ("Toyota", "Yaris", "Sedan", 7500),
    ("Toyota", "Camry", "Sedan", 16000), ("Honda", "City", "Sedan", 8500),
    ("Honda", "Civic", "Sedan", 12000), ("Hyundai", "Elantra", "Sedan", 10000),
    ("Hyundai", "Sonata", "Sedan", 13000), ("Changan", "Alsvin", "Sedan", 7000),
    ("Proton", "Saga", "Sedan", 6500),
    ("KIA", "Sportage", "SUV", 15000), ("KIA", "Stonic", "SUV", 10500),
    ("Toyota", "Fortuner", "SUV", 25000), ("Toyota", "Prado", "SUV", 35000),
    ("Hyundai", "Tucson", "SUV", 17000), ("MG", "HS", "SUV", 14000),
    ("Honda", "BR-V", "SUV", 11000), ("Honda", "HR-V", "SUV", 13500),
    ("Haval", "H6", "SUV", 15500), ("Changan", "Oshan X7", "SUV", 14500),
    ("Suzuki", "Every", "Van", 7000), ("Suzuki", "Bolan", "Van", 6500),
    ("Suzuki", "APV", "Van", 8500), ("Toyota", "HiAce", "Van", 22000),
    ("Hyundai", "H1", "Van", 24000),
    ("Toyota", "Hilux", "Pickup", 18000), ("Isuzu", "D-Max", "Pickup", 17000),
    ("Suzuki", "Ravi", "Pickup", 6000), ("Hyundai", "Porter", "Pickup", 9000),
]
PLATE_PREFIXES = ["LEA", "LEB", "LEC", "LED", "LEE", "KHI", "KHA", "ISB", "RWP", "FSD", "MLT", "PSH", "GRW", "SKT"]

REJECT_REASONS = [
    "Vehicle is needed for scheduled maintenance",
    "Dates clash with a corporate booking",
    "Driving licence photo was not clear",
    "Customer could not be reached",
    "Please request a smaller vehicle for these dates",
]
RETURN_NOTES = [
    "", "", "", "Returned clean, no issues", "Fuel tank was half empty",
    "Minor scratch on the rear bumper", "Interior cleaned before return",
    "Tyre pressure low, topped up", "All documents handed back", "Small dent on left door, photos taken",
]

WINDOW_PAST = 240  # rentals start up to this many days ago
WINDOW_FUTURE = 75  # ... and up to this many days ahead


# ------------------------------------------------------------------ helpers
def _at(rng, base, offset_days, hour_from=8, hour_to=21):
    """A datetime `offset_days` from `base`, at a random time of day (never in the future)."""
    t = base + timedelta(days=offset_days, seconds=rng.randint(hour_from * 3600, hour_to * 3600))
    return min(t, now_utc() - timedelta(minutes=1))


def _round500(n):
    return max(3000, int(round(n / 500.0)) * 500)


def _blocks(start_a, end_a, start_b, end_b):
    """Do two inclusive day ranges touch or overlap (with a one-day buffer)?"""
    return not (end_a + 1 < start_b or start_a - 1 > end_b)


def _day(base, dt):
    return (dt - base).days


# ----------------------------------------------------------------- generate
def generate(db, vehicles=40, customers=60, rentals=1500, seed=42, base=None, log=print):
    """Insert the records and return a dict of counts. `base` is 'today' (a midnight datetime)."""
    rng = random.Random(seed)
    base = base or today()

    # ---- customers
    taken_emails = {u["email"] for u in db.users.find({}, {"email": 1})}
    pw_hash = generate_password_hash(CUSTOMER_PASSWORD)  # one hash, reused: they all share the demo password
    new_users = []
    n = 0
    while len(new_users) < customers:
        n += 1
        first, last = rng.choice(FIRST), rng.choice(LAST)
        email = f"{first}.{last}{n}@mail.pk".lower()
        if email in taken_emails:
            continue
        taken_emails.add(email)
        new_users.append(
            {
                "_id": ObjectId(),
                "name": f"{first} {last}",
                "email": email,
                "passwordHash": pw_hash,
                "role": "customer",
                "createdAt": _at(rng, base, -rng.randint(1, 320)),
                "seedBatch": TAG,
            }
        )
    if new_users:
        db.users.insert_many(new_users)
    log(f"  customers  +{len(new_users)}")

    # ---- vehicles
    taken_plates = {v["plate"] for v in db.vehicles.find({}, {"plate": 1})}
    new_vehicles = []
    while len(new_vehicles) < vehicles:
        make, model, vtype, base_rate = rng.choice(CATALOG)
        plate = f"{rng.choice(PLATE_PREFIXES)}-{rng.randint(1000, 9999)}"
        if plate in taken_plates:
            continue
        taken_plates.add(plate)
        new_vehicles.append(
            {
                "_id": ObjectId(),
                "make": make,
                "model": model,
                "year": rng.randint(2018, 2025),
                "type": vtype,
                "plate": plate,
                "dailyRate": _round500(base_rate * rng.uniform(0.9, 1.1)),
                "status": "maintenance" if rng.random() < 0.08 else "available",
                "createdAt": _at(rng, base, -rng.randint(30, 400)),
                "seedBatch": TAG,
            }
        )
    if new_vehicles:
        db.vehicles.insert_many(new_vehicles)
    log(f"  vehicles   +{len(new_vehicles)}")

    fleet = list(db.vehicles.find({}))  # new and old vehicles
    people = list(db.users.find({"role": "customer"}))
    if not fleet or not people:
        raise SystemExit("Need at least one vehicle and one customer. Run seed.py first.")
    weights = [rng.random() ** 2 + 0.05 for _ in people]  # a few customers rent a lot, most rent rarely

    # ---- what is already booked (so a second run never clashes with the first)
    busy = defaultdict(list)  # vehicleId -> [(start_day, end_day)]
    for r in db.rentals.find({"status": {"$in": ["pending", "approved", "returned"]}}):
        busy[r["vehicleId"]].append((_day(base, r["startDate"]), _day(base, r["endDate"])))

    def is_free(vid, s, e):
        return all(not _blocks(s, e, s2, e2) for s2, e2 in busy[vid])

    n_block = int(rentals * 0.88)
    n_rejected = int(rentals * 0.07)
    n_cancelled = rentals - n_block - n_rejected

    rental_docs, return_docs = [], []

    def base_doc(v, user, s, e, status, created):
        days = e - s + 1
        return {
            "_id": ObjectId(),
            "userId": user["_id"],
            "vehicleId": v["_id"],
            "startDate": base + timedelta(days=s),
            "endDate": base + timedelta(days=e),
            "days": days,
            "totalCost": days * v["dailyRate"],
            "status": status,
            "createdAt": created,
            "seedBatch": TAG,
        }

    def created_for(start):
        lead = rng.randint(1, 21)  # customers book 1 to 3 weeks ahead
        return _at(rng, base, min(start - lead, -rng.randint(0, 5)))

    lengths, length_w = [1, 2, 3, 4, 5, 7, 10, 14, 21], [6, 18, 20, 16, 12, 12, 7, 6, 3]

    # ---- rentals that really occupy a vehicle: returned / approved / pending
    placed, attempts = 0, 0
    while placed < n_block and attempts < n_block * 60:
        attempts += 1
        v = rng.choice(fleet)
        length = rng.choices(lengths, length_w)[0]
        maintenance = v["status"] == "maintenance"
        s = rng.randint(-WINDOW_PAST, -length - 1 if maintenance else WINDOW_FUTURE)
        e = s + length - 1
        late, status = 0, "approved"
        busy_until = e
        if e < 0:  # in the past
            if e >= -14 and not maintenance and rng.random() < 0.15:
                status, busy_until = "approved", 0  # not returned yet: shows up as overdue
            else:
                status = "returned"
                late = min(rng.choices([0, 1, 2, 3, 5], [84, 7, 5, 3, 1])[0], -e)
                busy_until = e + late
        elif s > 0 and rng.random() < 0.25:
            status = "pending"
        if not is_free(v["_id"], s, busy_until):
            continue
        busy[v["_id"]].append((s, busy_until))
        user = rng.choices(people, weights)[0]
        created = created_for(s)
        doc = base_doc(v, user, s, e, status, created)
        if status != "pending":
            doc["decidedAt"] = min(created + timedelta(hours=rng.randint(1, 30)), now_utc() - timedelta(minutes=1))
        rental_docs.append(doc)
        if status == "returned":
            returned_at = base + timedelta(days=busy_until)
            return_docs.append(
                {
                    "rentalId": doc["_id"],
                    "returnedAt": returned_at,
                    "lateDays": late,
                    "lateFee": int(round(late * v["dailyRate"] * LATE_FEE_MULTIPLIER)),
                    "conditionNotes": rng.choice(RETURN_NOTES),
                    "createdAt": _at(rng, base, busy_until),
                    "seedBatch": TAG,
                }
            )
        placed += 1

    # ---- requests that were turned down, or withdrawn by the customer (they don't block anything)
    for status, count in (("rejected", n_rejected), ("cancelled", n_cancelled)):
        for _ in range(count):
            v = rng.choice(fleet)
            s = rng.randint(-120, 60)
            e = s + rng.choices(lengths, length_w)[0] - 1
            created = created_for(s)
            doc = base_doc(v, rng.choices(people, weights)[0], s, e, status, created)
            if status == "rejected":
                doc["rejectReason"] = rng.choice(REJECT_REASONS)
                doc["decidedAt"] = min(created + timedelta(hours=rng.randint(1, 48)), now_utc() - timedelta(minutes=1))
            rental_docs.append(doc)

    for i in range(0, len(rental_docs), 500):
        db.rentals.insert_many(rental_docs[i : i + 500], ordered=False)
    for i in range(0, len(return_docs), 500):
        db.returns.insert_many(return_docs[i : i + 500], ordered=False)

    by_status = defaultdict(int)
    for d in rental_docs:
        by_status[d["status"]] += 1
    log(f"  rentals    +{len(rental_docs)}  " + ", ".join(f"{k} {v}" for k, v in sorted(by_status.items())))
    log(f"  returns    +{len(return_docs)}")
    if new_users:
        log("  sample customer logins: " + ", ".join(u["email"] for u in new_users[:3]) + f"  (password {CUSTOMER_PASSWORD})")
    return {
        "customers": len(new_users),
        "vehicles": len(new_vehicles),
        "rentals": len(rental_docs),
        "returns": len(return_docs),
        "byStatus": dict(by_status),
    }


# -------------------------------------------------------------------- checks
def check(db, log=print):
    """Verify the data follows the rules. Returns a list of problem strings (empty = all good)."""
    problems = []

    # 1. approved rentals of the same vehicle must not overlap
    per_vehicle = defaultdict(list)
    for r in db.rentals.find({"status": "approved"}, {"vehicleId": 1, "startDate": 1, "endDate": 1}):
        per_vehicle[r["vehicleId"]].append(r)
    for vid, rows in per_vehicle.items():
        rows.sort(key=lambda r: r["startDate"])
        for a, b in zip(rows, rows[1:]):
            if b["startDate"] <= a["endDate"]:
                problems.append(f"overlap on vehicle {vid}: {a['_id']} and {b['_id']}")

    # 2. every returned rental has exactly one return record, and no orphan returns
    returned_ids = {r["_id"] for r in db.rentals.find({"status": "returned"}, {"_id": 1})}
    return_ids = [x["rentalId"] for x in db.returns.find({}, {"rentalId": 1})]
    if len(return_ids) != len(set(return_ids)):
        problems.append("a rental has more than one return record")
    for rid in returned_ids - set(return_ids):
        problems.append(f"returned rental {rid} has no return record")
    for rid in set(return_ids) - returned_ids:
        problems.append(f"return record points at rental {rid}, which is not 'returned'")

    # 3. money and dates add up
    rate = {v["_id"]: v["dailyRate"] for v in db.vehicles.find({}, {"dailyRate": 1})}
    rent = {
        r["_id"]: r
        for r in db.rentals.find(
            {}, {"vehicleId": 1, "startDate": 1, "endDate": 1, "days": 1, "totalCost": 1, "seedBatch": 1}
        )
    }
    for r in rent.values():
        if r["endDate"] < r["startDate"]:
            problems.append(f"rental {r['_id']} ends before it starts")
        if r["days"] != (r["endDate"] - r["startDate"]).days + 1:
            problems.append(f"rental {r['_id']} has the wrong day count")
        if r["vehicleId"] in rate and r["totalCost"] % rate[r["vehicleId"]] and r.get("seedBatch") == TAG:
            problems.append(f"rental {r['_id']} total is not days x rate")
    for x in db.returns.find({}):
        r = rent.get(x["rentalId"])
        if not r:
            continue
        late = max(0, (x["returnedAt"] - r["endDate"]).days)
        if x["lateDays"] != late:
            problems.append(f"return {x['_id']} says {x['lateDays']} late days, dates say {late}")
        if r["vehicleId"] in rate and x["lateFee"] != int(round(late * rate[r["vehicleId"]] * LATE_FEE_MULTIPLIER)):
            problems.append(f"return {x['_id']} has the wrong late fee")

    counts = {c: db[c].count_documents({}) for c in ("users", "vehicles", "rentals", "returns")}
    log("  totals in the database: " + ", ".join(f"{k} {v}" for k, v in counts.items()))
    log("  all rules hold" if not problems else f"  {len(problems)} problem(s) found")
    for p in problems[:20]:
        log("   - " + p)
    return problems


def purge(db, log=print):
    for name in ("returns", "rentals", "vehicles", "users"):
        n = db[name].delete_many({"seedBatch": TAG}).deleted_count
        log(f"  removed {n} {name}")


# ----------------------------------------------------------------------- cli
def main():
    ap = argparse.ArgumentParser(description="Add lots of realistic records to the database.")
    ap.add_argument("--vehicles", type=int, default=40, help="new vehicles to add (default 40)")
    ap.add_argument("--customers", type=int, default=60, help="new customers to add (default 60)")
    ap.add_argument("--rentals", type=int, default=1500, help="rentals to add (default 1500)")
    ap.add_argument("--seed", type=int, default=42, help="random seed; change it to get different data")
    ap.add_argument("--check", action="store_true", help="only check the data against the rules")
    ap.add_argument("--purge", action="store_true", help="remove everything this script added")
    args = ap.parse_args()

    db = create_app().db
    if args.purge:
        print("Removing bulk records...")
        purge(db)
    elif args.check:
        print("Checking the data...")
        raise SystemExit(1 if check(db) else 0)
    else:
        print("Adding records...")
        generate(db, args.vehicles, args.customers, args.rentals, args.seed)
        print("Checking the data...")
        problems = check(db)
        print(f"Done. Customers log in with their email and the password {CUSTOMER_PASSWORD}.")
        raise SystemExit(1 if problems else 0)


if __name__ == "__main__":
    main()
