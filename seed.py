"""Fill the database with an admin, a demo customer and some vehicles.

Run once:  python seed.py
Safe to run again: it skips anything that already exists.
"""
from datetime import datetime, timezone

from werkzeug.security import generate_password_hash

from app import create_app

USERS = [
    {"name": "Admin", "email": "admin@rental.pk", "password": "admin123", "role": "admin"},
    {"name": "Demo Customer", "email": "customer@rental.pk", "password": "customer123", "role": "customer"},
    {"name": "Talha Sheikh", "email": "talha.sheikh2@mail.pk", "password": "customer123", "role": "customer"},
]

# daily rates are in PKR
VEHICLES = [
    ("Suzuki", "Alto", 2023, "Hatchback", "LEA-2301", 5000),
    ("Suzuki", "Cultus", 2022, "Hatchback", "KHI-4412", 6000),
    ("Toyota", "Corolla", 2022, "Sedan", "LEB-8890", 9000),
    ("Honda", "City", 2023, "Sedan", "ISB-1207", 8500),
    ("Honda", "Civic", 2021, "Sedan", "KHI-7731", 12000),
    ("KIA", "Sportage", 2023, "SUV", "LEC-5520", 15000),
    ("Toyota", "Fortuner", 2022, "SUV", "ISB-9001", 25000),
    ("Suzuki", "Every", 2021, "Van", "KHI-3358", 7000),
    ("Toyota", "Hilux", 2022, "Pickup", "LEA-6674", 18000),
]


def main():
    app = create_app()
    db = app.db
    for u in USERS:
        if db.users.find_one({"email": u["email"]}):
            continue
        db.users.insert_one(
            {
                "name": u["name"],
                "email": u["email"],
                "passwordHash": generate_password_hash(u["password"]),
                "role": u["role"],
                "createdAt": datetime.now(timezone.utc).replace(tzinfo=None),
            }
        )
        print("created user", u["email"])
    for make, model, year, vtype, plate, rate in VEHICLES:
        if db.vehicles.find_one({"plate": plate}):
            continue
        db.vehicles.insert_one(
            {
                "make": make,
                "model": model,
                "year": year,
                "type": vtype,
                "plate": plate,
                "dailyRate": rate,
                "status": "available",
                "createdAt": datetime.now(timezone.utc).replace(tzinfo=None),
            }
        )
        print("created vehicle", make, model, plate)
    print("Done. Log in as admin@rental.pk / admin123")


if __name__ == "__main__":
    main()
