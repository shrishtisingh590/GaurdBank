import os

from flask import Flask, redirect, request, session, url_for
from werkzeug.middleware.proxy_fix import ProxyFix

import admin
import auth
import bank
import forex
import products
import split
import db
from config import Config
from helpers import check_csrf, get_csrf_token


def create_app():
    # templates and static files live in the Frontend folder, next to Backend
    frontend = os.path.join(os.path.dirname(__file__), "..", "Frontend")
    app = Flask(__name__,
                template_folder=os.path.join(frontend, "templates"),
                static_folder=os.path.join(frontend, "static"))
    app.config.from_object(Config)

    if not app.config["SECRET_KEY"] or app.config["SECRET_KEY"] == "change-me":
        raise RuntimeError("Set SECRET_KEY in your .env file (see .env.example)")

    db.init_app(app)

    # behind a host like Render, take the real client IP from X-Forwarded-For
    if os.getenv("BEHIND_PROXY") == "1":
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)
    app.register_blueprint(auth.bp)
    app.register_blueprint(bank.bp)
    app.register_blueprint(admin.bp)
    app.register_blueprint(products.bp)
    app.register_blueprint(split.bp)
    app.register_blueprint(forex.bp)

    @app.before_request
    def csrf_protect():
        if request.method == "POST":
            check_csrf()

    app.jinja_env.globals["csrf_token"] = get_csrf_token

    @app.after_request
    def security_headers(response):
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.route("/")
    def index():
        if session.get("role") == "admin":
            return redirect(url_for("admin.home"))
        if "user_id" in session:
            return redirect(url_for("bank.dashboard"))
        return redirect(url_for("auth.login"))

    return app


app = create_app()

if __name__ == "__main__":
    # local run, only reachable from this computer
    app.run(host="127.0.0.1", port=5000, debug=os.getenv("FLASK_DEBUG") == "1")
