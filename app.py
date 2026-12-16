"""Mini Bank - entry point. Run with:  python app.py"""
from flask import Flask

import db
from config import Config


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)

    if not app.config["SECRET_KEY"] or app.config["SECRET_KEY"] == "change-me":
        raise RuntimeError("Set SECRET_KEY in your .env file (see .env.example)")

    db.init_app(app)

    @app.route("/")
    def index():
        return "Mini Bank is running"

    return app


app = create_app()

if __name__ == "__main__":
    import os
    # 127.0.0.1 means only this computer can open the app (lab use only)
    app.run(host="127.0.0.1", port=5000, debug=os.getenv("FLASK_DEBUG") == "1")
