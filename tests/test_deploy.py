import os
import sys

import mongomock
import pytest
from pymongo.errors import DuplicateKeyError
from werkzeug.security import check_password_hash, generate_password_hash

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import change_password  # noqa: E402
from app import HOST_ENV_VARS, apply_admin_password, create_app  # noqa: E402


@pytest.fixture()
def db():
    return mongomock.MongoClient().db


def test_healthz_needs_no_login_and_no_data(db):
    r = create_app(db).test_client().get("/healthz")
    assert r.status_code == 200 and r.get_json() == {"ok": True}


def test_cookie_is_secure_only_when_asked(db, monkeypatch):
    for v in HOST_ENV_VARS:
        monkeypatch.delenv(v, raising=False)
    monkeypatch.delenv("COOKIE_SECURE", raising=False)
    assert create_app(db).config["SESSION_COOKIE_SECURE"] is False  # plain http on your own computer
    monkeypatch.setenv("COOKIE_SECURE", "1")
    monkeypatch.setenv("SECRET_KEY", "a-long-random-test-secret")
    app = create_app(db)
    assert app.config["SESSION_COOKIE_SECURE"] is True
    # and the login cookie really carries the Secure flag
    c = app.test_client()
    c.post("/api/register", json={"name": "Ali", "email": "ali@t.pk", "password": "secret1"})
    r = c.post("/api/login", json={"email": "ali@t.pk", "password": "secret1"})
    assert "Secure" in r.headers["Set-Cookie"] and "HttpOnly" in r.headers["Set-Cookie"]


def test_change_password(db):
    app = create_app(db)
    db.users.insert_one({"name": "Admin", "email": "admin@t.pk", "passwordHash": generate_password_hash("admin123"), "role": "admin"})
    with pytest.raises(ValueError):
        change_password.set_password(db, "admin@t.pk", "short")
    assert change_password.set_password(db, "Admin@T.pk", "a-much-better-one") is True  # email is case-insensitive
    assert change_password.set_password(db, "nobody@t.pk", "a-much-better-one") is False
    assert check_password_hash(db.users.find_one({"email": "admin@t.pk"})["passwordHash"], "a-much-better-one")
    c = app.test_client()
    assert c.post("/api/login", json={"email": "admin@t.pk", "password": "admin123"}).status_code == 401
    assert c.post("/api/login", json={"email": "admin@t.pk", "password": "a-much-better-one"}).status_code == 200


def _admin_db():
    d = mongomock.MongoClient().db
    d.users.insert_one({"email": "admin@rental.pk", "passwordHash": generate_password_hash("admin123"), "role": "admin"})
    return d


def test_admin_password_from_hosting_dashboard_is_applied_at_start(monkeypatch):
    d = _admin_db()
    monkeypatch.setenv("ADMIN_PASSWORD", "a-new-long-password")
    create_app(d)  # this is what happens when the site starts on Render
    h = d.users.find_one({"email": "admin@rental.pk"})["passwordHash"]
    assert check_password_hash(h, "a-new-long-password") and not check_password_hash(h, "admin123")


def test_admin_login_works_with_the_new_password_only(monkeypatch):
    d = _admin_db()
    monkeypatch.setenv("ADMIN_PASSWORD", "a-new-long-password")
    c = create_app(d).test_client()
    assert c.post("/api/login", json={"email": "admin@rental.pk", "password": "admin123"}).status_code == 401
    assert c.post("/api/login", json={"email": "admin@rental.pk", "password": "a-new-long-password"}).status_code == 200


def test_without_admin_password_variable_nothing_changes(monkeypatch):
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    d = _admin_db()
    before = d.users.find_one({"email": "admin@rental.pk"})["passwordHash"]
    create_app(d)
    assert d.users.find_one({"email": "admin@rental.pk"})["passwordHash"] == before


def test_short_admin_password_stops_the_start_instead_of_going_online(monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "short")
    with pytest.raises(RuntimeError, match="at least 8"):
        create_app(_admin_db())


def test_admin_account_is_created_when_the_database_has_none():
    """A brand-new Atlas database (seed.py never ran): ADMIN_PASSWORD must create the admin."""
    d = mongomock.MongoClient().db
    assert apply_admin_password(d, email="Boss@X.pk", password="long-enough-pw") is True
    u = d.users.find_one({"email": "boss@x.pk"})  # stored lower-case, like every other email
    assert u["role"] == "admin" and u["name"] == "Admin"
    assert check_password_hash(u["passwordHash"], "long-enough-pw")
    assert d.users.count_documents({}) == 1


def test_fresh_render_database_lets_the_admin_log_in(monkeypatch):
    """The exact first start on Render: empty database, only ADMIN_PASSWORD set."""
    monkeypatch.setenv("ADMIN_PASSWORD", "a-new-long-password")
    monkeypatch.delenv("ADMIN_EMAIL", raising=False)
    d = mongomock.MongoClient().db
    c = create_app(d).test_client()
    r = c.post("/api/login", json={"email": "admin@rental.pk", "password": "a-new-long-password"})
    assert r.status_code == 200 and r.get_json()["role"] == "admin"
    assert c.get("/api/stats").status_code == 200  # and the admin pages work
    create_app(d)  # a restart (or the second worker) must not create a second account
    assert d.users.count_documents({"email": "admin@rental.pk"}) == 1


def test_two_workers_creating_the_admin_at_the_same_moment_do_not_crash():
    """gunicorn starts 2 workers; both may try to create the account. The loser must not fail."""
    real = mongomock.MongoClient().db.users

    class RacingUsers:
        calls = 0

        def update_one(self, flt, update, upsert=False):
            RacingUsers.calls += 1
            if upsert and RacingUsers.calls == 1:
                # the other worker inserts the account just before ours does
                real.insert_one({"email": flt["email"], "passwordHash": "other-worker", "role": "admin", "name": "Admin"})
                raise DuplicateKeyError("E11000 duplicate key error")
            return real.update_one(flt, update, upsert=upsert)

    class FakeDb:
        users = RacingUsers()

    assert apply_admin_password(FakeDb(), password="long-enough-pw") is True
    assert real.count_documents({}) == 1
    assert check_password_hash(real.find_one({"email": "admin@rental.pk"})["passwordHash"], "long-enough-pw")


def test_online_site_refuses_the_public_default_secret_key(db, monkeypatch):
    for v in HOST_ENV_VARS:
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("COOKIE_SECURE", "1")  # = the site is online over https
    monkeypatch.delenv("SECRET_KEY", raising=False)
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        create_app(db)
    monkeypatch.setenv("SECRET_KEY", "dev-secret-change-me")  # typing the default by hand is no better
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        create_app(db)


def test_default_key_is_still_fine_on_your_own_computer(db, monkeypatch):
    for v in HOST_ENV_VARS:
        monkeypatch.delenv(v, raising=False)
    monkeypatch.delenv("COOKIE_SECURE", raising=False)
    monkeypatch.delenv("SECRET_KEY", raising=False)
    assert create_app(db)  # plain http on localhost: no error


# ---------------------------------------------------------------- Vercel
ROOT = os.path.dirname(os.path.dirname(__file__))


def test_vercel_entrypoint_points_at_a_real_flask_app(monkeypatch):
    import importlib
    import tomllib

    cfg = tomllib.load(open(os.path.join(ROOT, "pyproject.toml"), "rb"))
    module, var = cfg["tool"]["vercel"]["entrypoint"].split(":")
    assert (module, var) == ("wsgi", "app")
    # wsgi.py builds the app when imported, so give it a database that exists
    import mongomock
    import pymongo

    monkeypatch.setattr(pymongo, "MongoClient", mongomock.MongoClient)
    monkeypatch.setattr("app.MongoClient", mongomock.MongoClient)
    monkeypatch.delenv("COOKIE_SECURE", raising=False)
    sys.modules.pop("wsgi", None)
    flask_app = getattr(importlib.import_module(module), var)
    assert flask_app.test_client().get("/healthz").status_code == 200


def test_pyproject_and_requirements_list_the_same_packages():
    import re
    import tomllib

    def name(line):
        return re.split(r"[<>=!~;\[ ]", line.strip(), maxsplit=1)[0].lower()

    cfg = tomllib.load(open(os.path.join(ROOT, "pyproject.toml"), "rb"))
    from_pyproject = {name(d) for d in cfg["project"]["dependencies"]}
    lines = open(os.path.join(ROOT, "requirements.txt")).read().splitlines()
    from_requirements = {name(l) for l in lines if l.strip() and not l.startswith("#")} - {"gunicorn"}  # gunicorn: Render only
    assert from_pyproject == from_requirements


def test_public_folder_is_an_exact_copy_of_static():
    """Vercel serves public/, everything else serves static/. Run `python sync_public.py` if this fails."""
    static, public = os.path.join(ROOT, "static"), os.path.join(ROOT, "public")
    assert sorted(os.listdir(static)) == sorted(os.listdir(public))
    for f in os.listdir(static):
        assert open(os.path.join(static, f), "rb").read() == open(os.path.join(public, f), "rb").read(), f


@pytest.mark.parametrize(
    "host_var, value",
    [
        ("VERCEL", "1"),
        ("RENDER", "true"),
        ("RAILWAY_ENVIRONMENT_NAME", "production"),  # Railway announces itself with RAILWAY_* variables
        ("RAILWAY_PROJECT_ID", "0d1b9c2e-0000-4000-8000-000000000000"),
        ("RAILWAY_SERVICE_ID", "5f3a7c1d-0000-4000-8000-000000000000"),
    ],
)
def test_hosts_are_recognised_without_any_extra_setting(db, monkeypatch, host_var, value):
    """On Vercel/Render/Railway the site is online even if COOKIE_SECURE was forgotten."""
    for v in (*HOST_ENV_VARS, "COOKIE_SECURE", "SECRET_KEY"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv(host_var, value)
    with pytest.raises(RuntimeError, match="SECRET_KEY"):  # no public default key online
        create_app(db)
    monkeypatch.setenv("SECRET_KEY", "a-long-random-test-secret")
    assert create_app(db).config["SESSION_COOKIE_SECURE"] is True


def test_cookie_secure_can_be_switched_off_explicitly(db, monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("SECRET_KEY", "a-long-random-test-secret")
    monkeypatch.setenv("COOKIE_SECURE", "0")
    assert create_app(db).config["SESSION_COOKIE_SECURE"] is False


def test_start_up_problem_is_shown_in_the_browser_not_a_blank_500(monkeypatch):
    import importlib

    for v in (*HOST_ENV_VARS, "COOKIE_SECURE", "SECRET_KEY"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("VERCEL", "1")  # online, but SECRET_KEY forgotten -> start-up fails
    sys.modules.pop("wsgi", None)
    broken = importlib.import_module("wsgi").app  # must not raise
    for path in ("/", "/healthz", "/api/vehicles"):
        r = broken.test_client().get(path)
        assert r.status_code == 500
        assert "SECRET_KEY" in r.get_json()["reason"]
    sys.modules.pop("wsgi", None)  # don't leave the broken module behind for other tests


# ---------------------------------------------------------------- Railway
def test_railway_start_command_runs_the_real_app_on_the_port_railway_gives():
    """Railpack would guess `gunicorn main:app` for a Flask project (there is no main.py here), so
    railpack.json must say what to run, and it must listen on every address on Railway's $PORT."""
    import json

    cmd = json.load(open(os.path.join(ROOT, "railpack.json")))["deploy"]["startCommand"]
    assert "gunicorn wsgi:app" in cmd
    assert "--bind 0.0.0.0:${PORT" in cmd  # Railway tells the app its port in $PORT
    assert not os.path.exists(os.path.join(ROOT, "main.py"))  # otherwise Railpack's own guess could apply


def test_railway_installs_from_requirements_with_gunicorn_included():
    """Railpack installs from requirements.txt when it exists (pyproject.toml is then ignored), so
    gunicorn has to be listed there. The Python version comes from .python-version."""
    reqs = open(os.path.join(ROOT, "requirements.txt")).read().lower()
    assert "gunicorn" in reqs and "flask" in reqs
    assert open(os.path.join(ROOT, ".python-version")).read().strip().startswith("3.")


def test_railway_without_secret_key_refuses_to_start(db, monkeypatch):
    """The dangerous case: a forgotten SECRET_KEY on Railway must stop the site, not use the public default."""
    for v in (*HOST_ENV_VARS, "COOKIE_SECURE", "SECRET_KEY"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("RAILWAY_ENVIRONMENT_NAME", "production")
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        create_app(db)


def test_railway_first_start_works_end_to_end(monkeypatch):
    """What Railway does on the first deploy: Railway variables + SECRET_KEY + ADMIN_PASSWORD, empty database."""
    for v in (*HOST_ENV_VARS, "COOKIE_SECURE"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("RAILWAY_ENVIRONMENT_NAME", "production")
    monkeypatch.setenv("SECRET_KEY", "a-long-random-test-secret")
    monkeypatch.setenv("ADMIN_PASSWORD", "a-new-long-password")
    app = create_app(mongomock.MongoClient().db)
    assert app.config["SESSION_COOKIE_SECURE"] is True  # Railway serves https
    c = app.test_client()
    assert c.get("/healthz").status_code == 200
    r = c.post("/api/login", json={"email": "admin@rental.pk", "password": "a-new-long-password"})
    assert r.status_code == 200 and "Secure" in r.headers["Set-Cookie"]
