"""Vehicle Rental Manager - Flask + MongoDB backend.

Collections
-----------
users     : name, email, passwordHash, role ("admin" | "customer")
vehicles  : make, model, year, type, plate, dailyRate, status ("available" | "maintenance")
rentals   : userId, vehicleId, startDate, endDate, days, totalCost,
            status ("pending" | "approved" | "rejected" | "cancelled" | "returned")
returns   : rentalId, returnedAt, lateDays, lateFee, conditionNotes

Sharding (optional, see sharding/README and shard_setup.py): only `rentals` is sharded, on a
hashed `vehicleId`. Every query that checks availability filters on vehicleId, so it is sent to
exactly one shard. The app code is the same with or without sharding.

Dates are whole days and INCLUSIVE: a rental from the 10th to the 12th is 3 days.
"Rented right now" is worked out from approved rentals, not stored on the vehicle.
"""
import os
from datetime import datetime, timedelta, timezone
from functools import wraps
from zoneinfo import ZoneInfo

from bson import ObjectId
from bson.errors import InvalidId
from flask import Flask, jsonify, request, send_from_directory, session
from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.errors import DuplicateKeyError
from werkzeug.security import check_password_hash, generate_password_hash

try:  # optional: lets you keep MONGO_URI in a .env file
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

VEHICLE_TYPES = ["Hatchback", "Sedan", "SUV", "Van", "Pickup"]
VEHICLE_STATUSES = ["available", "maintenance"]
LATE_FEE_MULTIPLIER = 1.5  # each late day costs 150% of the daily rate
TZ = ZoneInfo(os.getenv("APP_TZ", "Asia/Karachi"))


# ---------------------------------------------------------------- helpers
class ApiError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message = message
        self.status = status


def now_utc():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def today():
    """Today's date in the app's timezone, as a midnight datetime (naive)."""
    n = datetime.now(TZ)
    return datetime(n.year, n.month, n.day)


def parse_date(value, field):
    try:
        return datetime.strptime(str(value), "%Y-%m-%d")
    except (ValueError, TypeError):
        raise ApiError(f"{field} must be a date like 2026-12-31")


def oid(value, label="id"):
    try:
        return ObjectId(str(value))
    except (InvalidId, TypeError):
        raise ApiError(f"Invalid {label}", 400)


def clean(doc):
    """Make a Mongo document JSON-safe (ObjectId -> str, datetime -> ISO date)."""
    if doc is None:
        return None
    out = {}
    for k, v in doc.items():
        if k == "passwordHash":
            continue
        if k == "_id":
            out["id"] = str(v)
        elif isinstance(v, ObjectId):
            out[k] = str(v)
        elif isinstance(v, datetime):
            out[k] = v.strftime("%Y-%m-%d")
        else:
            out[k] = v
    return out


def need(data, *fields):
    for f in fields:
        if data.get(f) in (None, ""):
            raise ApiError(f"{f} is required")


def use_dns_servers(servers=None, keep_system=True):
    """Give the Atlas "mongodb+srv://" lookup some backup DNS servers.

    A mongodb+srv:// link is not a server address, it is a name that must be looked up in DNS
    first. Some networks (phone hotspots, hotels, campuses) have a DNS that never answers that
    kind of lookup, so the app waits ~20 seconds and then fails. Put this in .env:

        DNS_SERVERS=8.8.8.8,1.1.1.1

    The network's own DNS is still asked first; the servers you list are only tried when it does
    not answer, so this cannot make a working network worse. Nothing changes when it is not set.
    keep_system=False asks only your servers (used by the tests). Returns the servers you gave.
    """
    if servers is None:
        servers = os.getenv("DNS_SERVERS", "")
    if isinstance(servers, str):
        servers = servers.replace(";", ",").split(",")
    servers = [s.strip() for s in servers if s and s.strip()]
    if not servers:
        return []
    import dns.resolver  # dnspython is installed together with pymongo

    resolver = dns.resolver.Resolver(configure=False)  # False = start with an empty list
    if keep_system:
        try:
            resolver.nameservers = list(dns.resolver.Resolver(configure=True).nameservers)
        except dns.resolver.NoResolverConfiguration:
            pass  # no system DNS found: your servers are all there is
    for s in servers:
        if s not in resolver.nameservers:
            resolver.nameservers.append(s)
    dns.resolver.default_resolver = resolver  # this is the one pymongo asks
    return servers


def apply_admin_password(db, email=None, password=None):
    """Set the admin's password from ADMIN_PASSWORD (and ADMIN_EMAIL, default admin@rental.pk).

    This is for hosting: you type the password in the hosting dashboard, and the site applies it
    when it starts, so you never need to reach the database from your own computer. If the database
    is brand new (seed.py was never run on it) there is no admin account yet, so it is created here;
    without that nobody could ever log in as admin on a fresh Render + Atlas site. Leave the
    variable out (or delete it after the first login) and nothing happens: the password stays as
    last set. Returns True if the admin account was created or updated. A password shorter than 8
    characters stops the start-up with a clear message instead of leaving a weak admin account online.
    """
    if password is None:
        password = os.getenv("ADMIN_PASSWORD", "")
    if not password:
        return False
    if len(password) < 8:
        raise RuntimeError("ADMIN_PASSWORD must be at least 8 characters.")
    email = (email or os.getenv("ADMIN_EMAIL", "admin@rental.pk")).strip().lower()
    pw_hash = generate_password_hash(password)
    try:
        db.users.update_one(
            {"email": email},
            {
                "$set": {"passwordHash": pw_hash},
                # only used when the account does not exist yet
                "$setOnInsert": {"name": "Admin", "role": "admin", "createdAt": now_utc()},
            },
            upsert=True,
        )
    except DuplicateKeyError:
        # Render starts 2 workers at the same moment and both tried to create the account:
        # the other one got there first, so the account exists now and only needs the password.
        db.users.update_one({"email": email}, {"$set": {"passwordHash": pw_hash}})
    return True


# Variables that a host sets by itself, so the app can tell it is online (https, public) without being told.
# Render sets RENDER, Vercel sets VERCEL, Railway sets the RAILWAY_* ones (RAILWAY_ENVIRONMENT is the older name).
HOST_ENV_VARS = (
    "RENDER",
    "VERCEL",
    "RAILWAY_ENVIRONMENT",
    "RAILWAY_ENVIRONMENT_NAME",
    "RAILWAY_PROJECT_ID",
    "RAILWAY_SERVICE_ID",
)


def is_online():
    """True when the site runs on a host (Render, Vercel and Railway announce themselves) or COOKIE_SECURE=1."""
    return os.getenv("COOKIE_SECURE") == "1" or any(os.getenv(v) for v in HOST_ENV_VARS)


def create_app(db=None):
    app = Flask(__name__, static_folder="static", static_url_path="")
    online = is_online()
    app.secret_key = os.getenv("SECRET_KEY", "dev-secret-change-me")
    if online and app.secret_key == "dev-secret-change-me":
        # The default key is public (it is in the code), so anyone could forge a login cookie with it.
        raise RuntimeError("Set SECRET_KEY to a long random text before putting the site online.")
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    # online = https, so the login cookie is Secure (COOKIE_SECURE=0 switches that off, e.g. for a test over http)
    app.config["SESSION_COOKIE_SECURE"] = online and os.getenv("COOKIE_SECURE") != "0"

    if db is None:
        use_dns_servers()  # only does something if DNS_SERVERS is set in .env
        client = MongoClient(
            os.getenv("MONGO_URI", "mongodb://localhost:27017"),
            serverSelectionTimeoutMS=5000,
        )
        db = client[os.getenv("DB_NAME", "vehicle_rental")]
    app.db = db

    users, vehicles, rentals, returns = db.users, db.vehicles, db.rentals, db.returns
    users.create_index("email", unique=True)
    vehicles.create_index("plate", unique=True)
    rentals.create_index([("vehicleId", ASCENDING), ("status", ASCENDING)])
    rentals.create_index([("userId", ASCENDING), ("createdAt", DESCENDING)])  # "My rentals"
    rentals.create_index([("status", ASCENDING), ("createdAt", DESCENDING)])  # admin list + filters
    returns.create_index("rentalId", unique=True)
    apply_admin_password(db)  # only does something if ADMIN_PASSWORD is set (see render.yaml)

    # ------------------------------------------------------------ errors
    @app.errorhandler(ApiError)
    def on_api_error(e):
        return jsonify(error=e.message), e.status

    @app.errorhandler(404)
    def on_404(_):
        if request.path.startswith("/api/"):
            return jsonify(error="Not found"), 404
        return send_from_directory(app.static_folder, "index.html")

    @app.errorhandler(500)
    def on_500(_):
        return jsonify(error="Something went wrong on the server"), 500

    # -------------------------------------------------------------- auth
    def current_user():
        uid = session.get("uid")
        if not uid:
            return None
        return users.find_one({"_id": ObjectId(uid)})

    def login_required(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            u = current_user()
            if not u:
                raise ApiError("Please log in first", 401)
            request.user = u
            return fn(*a, **kw)

        return wrapper

    def admin_required(fn):
        @wraps(fn)
        @login_required
        def wrapper(*a, **kw):
            if request.user["role"] != "admin":
                raise ApiError("Admins only", 403)
            return fn(*a, **kw)

        return wrapper

    @app.post("/api/register")
    def register():
        d = request.get_json(silent=True) or {}
        need(d, "name", "email", "password")
        email = d["email"].strip().lower()
        if "@" not in email or "." not in email.split("@")[-1]:
            raise ApiError("Enter a valid email")
        if len(d["password"]) < 6:
            raise ApiError("Password must be at least 6 characters")
        doc = {
            "name": d["name"].strip(),
            "email": email,
            "passwordHash": generate_password_hash(d["password"]),
            "role": "customer",  # admins are created with seed.py, never via the API
            "createdAt": now_utc(),
        }
        try:
            res = users.insert_one(doc)
        except DuplicateKeyError:
            raise ApiError("That email is already registered", 409)
        session["uid"] = str(res.inserted_id)
        return jsonify(clean(users.find_one({"_id": res.inserted_id}))), 201

    @app.post("/api/login")
    def login():
        d = request.get_json(silent=True) or {}
        need(d, "email", "password")
        u = users.find_one({"email": d["email"].strip().lower()})
        if not u or not check_password_hash(u["passwordHash"], d["password"]):
            raise ApiError("Wrong email or password", 401)
        session["uid"] = str(u["_id"])
        return jsonify(clean(u))

    @app.post("/api/logout")
    def logout():
        session.clear()
        return jsonify(ok=True)

    @app.get("/api/me")
    def me():
        u = current_user()
        return jsonify(clean(u) if u else None)

    # ---------------------------------------------------------- vehicles
    def overlapping_rentals(vehicle_id, start, end, exclude_id=None):
        """Approved rentals that clash with [start, end] (inclusive dates).

        Two stays clash when A starts on/before B ends AND A ends on/after B starts.
        """
        q = {
            "vehicleId": vehicle_id,
            "status": "approved",
            "startDate": {"$lte": end},
            "endDate": {"$gte": start},
        }
        if exclude_id:
            q["_id"] = {"$ne": exclude_id}
        return list(rentals.find(q))

    def vehicle_payload(v, rented_ids):
        out = clean(v)
        out["rentedNow"] = v["_id"] in rented_ids
        return out

    def rented_now_ids():
        t = today()
        return {
            r["vehicleId"]
            for r in rentals.find(
                {"status": "approved", "startDate": {"$lte": t}, "endDate": {"$gte": t}}
            )
        }

    def validate_vehicle(d, partial=False):
        if not partial:
            need(d, "make", "model", "year", "type", "plate", "dailyRate")
        out = {}
        for f in ("make", "model", "plate"):
            if f in d:
                out[f] = str(d[f]).strip()
                if not out[f]:
                    raise ApiError(f"{f} is required")
        if "plate" in out:
            out["plate"] = out["plate"].upper()
        if "year" in d:
            try:
                out["year"] = int(d["year"])
            except (ValueError, TypeError):
                raise ApiError("year must be a number")
            if not 1980 <= out["year"] <= datetime.now().year + 1:
                raise ApiError("year looks wrong")
        if "dailyRate" in d:
            try:
                out["dailyRate"] = int(d["dailyRate"])
            except (ValueError, TypeError):
                raise ApiError("dailyRate must be a whole number")
            if out["dailyRate"] <= 0:
                raise ApiError("dailyRate must be more than 0")
        if "type" in d:
            if d["type"] not in VEHICLE_TYPES:
                raise ApiError("type must be one of: " + ", ".join(VEHICLE_TYPES))
            out["type"] = d["type"]
        if "status" in d:
            if d["status"] not in VEHICLE_STATUSES:
                raise ApiError("status must be available or maintenance")
            out["status"] = d["status"]
        return out

    @app.get("/api/vehicles")
    @login_required
    def list_vehicles():
        q = {}
        if request.args.get("type"):
            q["type"] = request.args["type"]
        if request.args.get("status"):
            q["status"] = request.args["status"]
        if request.args.get("q"):
            import re

            rx = {"$regex": re.escape(request.args["q"]), "$options": "i"}
            q["$or"] = [{"make": rx}, {"model": rx}, {"plate": rx}]
        docs = list(vehicles.find(q).sort([("make", 1), ("model", 1)]))

        # optional: only vehicles free for a date range
        s, e = request.args.get("from"), request.args.get("to")
        if s and e:
            start, end = parse_date(s, "from"), parse_date(e, "to")
            if end < start:
                raise ApiError("'to' date must not be before 'from' date")
            docs = [
                v
                for v in docs
                if v["status"] == "available"
                and not overlapping_rentals(v["_id"], start, end)
            ]
        rented = rented_now_ids()
        return jsonify([vehicle_payload(v, rented) for v in docs])

    @app.get("/api/vehicles/<vid>/bookings")
    @login_required
    def vehicle_bookings(vid):
        """Upcoming/ongoing approved date ranges, so the UI can show what is taken."""
        rs = rentals.find(
            {"vehicleId": oid(vid), "status": "approved", "endDate": {"$gte": today()}}
        ).sort("startDate", 1)
        return jsonify(
            [
                {
                    "startDate": r["startDate"].strftime("%Y-%m-%d"),
                    "endDate": r["endDate"].strftime("%Y-%m-%d"),
                }
                for r in rs
            ]
        )

    @app.post("/api/vehicles")
    @admin_required
    def add_vehicle():
        d = request.get_json(silent=True) or {}
        doc = validate_vehicle(d)
        doc.setdefault("status", "available")
        doc["createdAt"] = now_utc()
        try:
            res = vehicles.insert_one(doc)
        except DuplicateKeyError:
            raise ApiError("A vehicle with that plate already exists", 409)
        return jsonify(clean(vehicles.find_one({"_id": res.inserted_id}))), 201

    @app.put("/api/vehicles/<vid>")
    @admin_required
    def edit_vehicle(vid):
        d = request.get_json(silent=True) or {}
        changes = validate_vehicle(d, partial=True)
        if not changes:
            raise ApiError("Nothing to update")
        try:
            res = vehicles.update_one({"_id": oid(vid)}, {"$set": changes})
        except DuplicateKeyError:
            raise ApiError("A vehicle with that plate already exists", 409)
        if res.matched_count == 0:
            raise ApiError("Vehicle not found", 404)
        return jsonify(clean(vehicles.find_one({"_id": oid(vid)})))

    @app.delete("/api/vehicles/<vid>")
    @admin_required
    def delete_vehicle(vid):
        _id = oid(vid)
        if rentals.count_documents(
            {"vehicleId": _id, "status": {"$in": ["pending", "approved"]}}
        ):
            raise ApiError(
                "This vehicle has pending or approved rentals. Reject or return them first.",
                409,
            )
        res = vehicles.delete_one({"_id": _id})
        if res.deleted_count == 0:
            raise ApiError("Vehicle not found", 404)
        return jsonify(ok=True)

    # ----------------------------------------------------------- rentals
    def rental_payload(r, vmap, umap, rmap):
        out = clean(r)
        v = vmap.get(r["vehicleId"])
        u = umap.get(r["userId"])
        out["vehicle"] = (
            {k: v[k] for k in ("make", "model", "year", "plate", "dailyRate")} if v else None
        )
        out["customer"] = {"name": u["name"], "email": u["email"]} if u else None
        ret = rmap.get(r["_id"])
        out["return"] = clean(ret) if ret else None
        return out

    def hydrate(rs):
        vmap = {v["_id"]: v for v in vehicles.find({"_id": {"$in": [r["vehicleId"] for r in rs]}})}
        umap = {u["_id"]: u for u in users.find({"_id": {"$in": [r["userId"] for r in rs]}})}
        rmap = {x["rentalId"]: x for x in returns.find({"rentalId": {"$in": [r["_id"] for r in rs]}})}
        return [rental_payload(r, vmap, umap, rmap) for r in rs]

    @app.post("/api/rentals")
    @login_required
    def request_rental():
        if request.user["role"] != "customer":
            raise ApiError("Only customers can request rentals", 403)
        d = request.get_json(silent=True) or {}
        need(d, "vehicleId", "startDate", "endDate")
        start, end = parse_date(d["startDate"], "startDate"), parse_date(d["endDate"], "endDate")
        if start < today():
            raise ApiError("Start date can't be in the past")
        if end < start:
            raise ApiError("End date can't be before the start date")
        if (end - start).days + 1 > 90:
            raise ApiError("Rentals are limited to 90 days")
        v = vehicles.find_one({"_id": oid(d["vehicleId"], "vehicleId")})
        if not v:
            raise ApiError("Vehicle not found", 404)
        if v["status"] != "available":
            raise ApiError("This vehicle is under maintenance and can't be rented", 409)
        if overlapping_rentals(v["_id"], start, end):
            raise ApiError("This vehicle is already booked for some of those dates", 409)
        dup = rentals.find_one(
            {
                "userId": request.user["_id"],
                "vehicleId": v["_id"],
                "status": "pending",
                "startDate": {"$lte": end},
                "endDate": {"$gte": start},
            }
        )
        if dup:
            raise ApiError("You already have a pending request for this vehicle on those dates", 409)
        days = (end - start).days + 1
        doc = {
            "userId": request.user["_id"],
            "vehicleId": v["_id"],
            "startDate": start,
            "endDate": end,
            "days": days,
            "totalCost": days * v["dailyRate"],
            "status": "pending",
            "createdAt": now_utc(),
        }
        res = rentals.insert_one(doc)
        return jsonify(hydrate([rentals.find_one({"_id": res.inserted_id})])[0]), 201

    @app.get("/api/rentals")
    @login_required
    def list_rentals():
        q = {}
        if request.user["role"] != "admin":
            q["userId"] = request.user["_id"]
        if request.args.get("status"):
            q["status"] = request.args["status"]
        rs = list(rentals.find(q).sort("createdAt", -1))
        return jsonify(hydrate(rs))

    def get_rental_or_404(rid):
        r = rentals.find_one({"_id": oid(rid)})
        if not r:
            raise ApiError("Rental not found", 404)
        return r

    @app.post("/api/rentals/<rid>/approve")
    @admin_required
    def approve(rid):
        r = get_rental_or_404(rid)
        if r["status"] != "pending":
            raise ApiError(f"Only pending requests can be approved (this one is {r['status']})", 409)
        v = vehicles.find_one({"_id": r["vehicleId"]})
        if not v or v["status"] != "available":
            raise ApiError("Vehicle is not available (maintenance or deleted)", 409)
        # another request may have been approved for the same dates since this one was made
        if overlapping_rentals(r["vehicleId"], r["startDate"], r["endDate"], exclude_id=r["_id"]):
            raise ApiError("Dates now clash with an already approved rental. Reject this one.", 409)
        rentals.update_one(
            {"_id": r["_id"]}, {"$set": {"status": "approved", "decidedAt": now_utc()}}
        )
        return jsonify(hydrate([rentals.find_one({"_id": r["_id"]})])[0])

    @app.post("/api/rentals/<rid>/reject")
    @admin_required
    def reject(rid):
        r = get_rental_or_404(rid)
        if r["status"] != "pending":
            raise ApiError(f"Only pending requests can be rejected (this one is {r['status']})", 409)
        reason = (request.get_json(silent=True) or {}).get("reason", "").strip()
        rentals.update_one(
            {"_id": r["_id"]},
            {"$set": {"status": "rejected", "rejectReason": reason, "decidedAt": now_utc()}},
        )
        return jsonify(hydrate([rentals.find_one({"_id": r["_id"]})])[0])

    @app.post("/api/rentals/<rid>/cancel")
    @login_required
    def cancel(rid):
        r = get_rental_or_404(rid)
        if r["userId"] != request.user["_id"]:
            raise ApiError("That isn't your rental", 403)
        if r["status"] != "pending":
            raise ApiError("Only pending requests can be cancelled", 409)
        rentals.update_one({"_id": r["_id"]}, {"$set": {"status": "cancelled"}})
        return jsonify(hydrate([rentals.find_one({"_id": r["_id"]})])[0])

    @app.post("/api/rentals/<rid>/return")
    @admin_required
    def mark_returned(rid):
        r = get_rental_or_404(rid)
        if r["status"] != "approved":
            raise ApiError("Only approved rentals can be returned", 409)
        d = request.get_json(silent=True) or {}
        returned_at = parse_date(d["returnedAt"], "returnedAt") if d.get("returnedAt") else today()
        if returned_at < r["startDate"]:
            raise ApiError("Return date can't be before the rental start date")
        v = vehicles.find_one({"_id": r["vehicleId"]}) or {"dailyRate": 0}
        late_days = max(0, (returned_at - r["endDate"]).days)
        late_fee = int(round(late_days * v["dailyRate"] * LATE_FEE_MULTIPLIER))
        try:
            returns.insert_one(
                {
                    "rentalId": r["_id"],
                    "returnedAt": returned_at,
                    "lateDays": late_days,
                    "lateFee": late_fee,
                    "conditionNotes": str(d.get("conditionNotes", "")).strip(),
                    "createdAt": now_utc(),
                }
            )
        except DuplicateKeyError:
            raise ApiError("This rental was already returned", 409)
        rentals.update_one({"_id": r["_id"]}, {"$set": {"status": "returned"}})
        return jsonify(hydrate([rentals.find_one({"_id": r["_id"]})])[0])

    @app.get("/api/returns")
    @admin_required
    def list_returns():
        rets = list(returns.find().sort("returnedAt", -1))
        rs = {r["_id"]: r for r in rentals.find({"_id": {"$in": [x["rentalId"] for x in rets]}})}
        payload = hydrate(list(rs.values()))
        by_id = {p["id"]: p for p in payload}
        out = []
        for x in rets:
            row = clean(x)
            row["rental"] = by_id.get(str(x["rentalId"]))
            out.append(row)
        return jsonify(out)

    # ------------------------------------------------------------- stats
    @app.get("/api/stats")
    @admin_required
    def stats():
        t = today()
        rented = rented_now_ids()
        total = vehicles.count_documents({})
        maintenance = vehicles.count_documents({"status": "maintenance"})
        revenue = sum(r["totalCost"] for r in rentals.find({"status": "returned"}))
        revenue += sum(x["lateFee"] for x in returns.find())
        return jsonify(
            totalVehicles=total,
            maintenance=maintenance,
            rentedNow=len(rented),
            availableNow=max(0, total - maintenance - len(rented)),
            pendingRequests=rentals.count_documents({"status": "pending"}),
            approvedUpcoming=rentals.count_documents({"status": "approved"}),
            overdue=rentals.count_documents({"status": "approved", "endDate": {"$lt": t}}),
            customers=users.count_documents({"role": "customer"}),
            revenue=revenue,
        )

    # --------------------------------------------------------------- web
    @app.get("/healthz")
    def healthz():
        """Lets a host (Render) check the server is alive. Touches no data."""
        return jsonify(ok=True)

    @app.get("/")
    def index():
        return send_from_directory(app.static_folder, "index.html")

    return app


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5000"))
    create_app().run(host="127.0.0.1", port=port, debug=True)
