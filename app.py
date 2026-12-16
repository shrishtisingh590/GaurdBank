"""Mini Bank - entry point. Run with:  python app.py"""
from flask import Flask, redirect, request, session, url_for

import auth
import bank
import db
from config import Config
from helpers import check_csrf, get_csrf_token


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)

    if not app.config["SECRET_KEY"] or app.config["SECRET_KEY"] == "change-me":
        raise RuntimeError("Set SECRET_KEY in your .env file (see .env.example)")

    db.init_app(app)
    app.register_blueprint(auth.bp)
    app.register_blueprint(bank.bp)

    # Every POST must carry the CSRF token; templates get csrf_token()
    @app.before_request
    def csrf_protect():
        if request.method == "POST":
            check_csrf()

    app.jinja_env.globals["csrf_token"] = get_csrf_token

    @app.after_request
    def security_headers(response):
        response.headers["X-Frame-Options"] = "DENY"            # no clickjacking
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"          # don't cache bank pages
        return response

    @app.route("/")
    def index():
        if "user_id" in session:
            return redirect(url_for("bank.dashboard"))
        return redirect(url_for("auth.login"))

    return app


app = create_app()

if __name__ == "__main__":
    import os
    # 127.0.0.1 means only this computer can open the app (lab use only)
    app.run(host="127.0.0.1", port=5000, debug=os.getenv("FLASK_DEBUG") == "1")
