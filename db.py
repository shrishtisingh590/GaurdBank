"""Database helper: one MySQL connection per request."""
import pymysql
from flask import current_app, g


def get_db():
    """Return the connection for this request, opening it on first use."""
    if "db" not in g:
        cfg = current_app.config
        g.db = pymysql.connect(
            host=cfg["DB_HOST"],
            port=cfg["DB_PORT"],
            user=cfg["DB_USER"],
            password=cfg["DB_PASSWORD"],
            database=cfg["DB_NAME"],
            cursorclass=pymysql.cursors.DictCursor,  # rows come back as dicts
            autocommit=False,  # we commit ourselves, so we can roll back on errors
        )
    return g.db


def close_db(error=None):
    """Close the connection at the end of every request."""
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_app(app):
    app.teardown_appcontext(close_db)
