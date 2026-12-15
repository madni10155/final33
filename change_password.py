"""Change a user's password (do this for the admin before the site goes online).

    python change_password.py admin@rental.pk

It asks for the new password twice. Nothing you type is shown on screen.
It changes the database that MONGO_URI in your .env points to.
"""
import sys
from getpass import getpass

from werkzeug.security import generate_password_hash

from app import create_app


def set_password(db, email, password):
    """Returns True if the user exists and was updated."""
    if len(password) < 8:
        raise ValueError("Use at least 8 characters.")
    res = db.users.update_one({"email": email.strip().lower()}, {"$set": {"passwordHash": generate_password_hash(password)}})
    return res.matched_count == 1


def main():
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python change_password.py <email>")
    email = sys.argv[1]
    pw = getpass("New password: ")
    if pw != getpass("Type it again: "):
        raise SystemExit("The two passwords are different. Nothing was changed.")
    try:
        ok = set_password(create_app().db, email, pw)
    except ValueError as e:
        raise SystemExit(str(e))
    print(f"Password changed for {email}." if ok else f"No user with the email {email}.")


if __name__ == "__main__":
    main()
