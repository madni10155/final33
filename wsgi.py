"""Entry point for a real web server (used when the site is hosted online):

    gunicorn wsgi:app        (Render: render.yaml, Railway: railpack.json)
    wsgi:app                 (Vercel, set in pyproject.toml)

`python app.py` is still the way to run it on your own computer.

If the site cannot start (wrong database address, missing SECRET_KEY, Atlas not letting the host in...)
every page shows the reason in plain text, instead of the host's empty "500" error page.
"""
import traceback

from app import create_app

try:
    app = create_app()
except Exception as e:  # noqa: BLE001 - we want to show *any* start-up problem
    traceback.print_exc()  # the full details also go to the host's log
    from flask import Flask, jsonify

    _reason = f"{type(e).__name__}: {e}"[:400]
    app = Flask(__name__)

    @app.route("/", defaults={"path": ""})
    @app.route("/<path:path>")
    def start_failed(path):
        return jsonify(error="The site could not start.", reason=_reason), 500
