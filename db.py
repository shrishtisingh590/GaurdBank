import ssl

import pymysql
from flask import g

from config import Config


def connect(use_database=True):
    # DB_SSL=1 is needed for hosted databases (e.g. TiDB Cloud), not for local MySQL
    return pymysql.connect(
        host=Config.DB_HOST,
        port=Config.DB_PORT,
        user=Config.DB_USER,
        password=Config.DB_PASSWORD,
        database=Config.DB_NAME if use_database else None,
        ssl=ssl.create_default_context() if Config.DB_SSL else None,
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=False,  # so we can rollback on errors
    )


def get_db():
    # one connection per request, stored in g
    if "db" not in g:
        g.db = connect()
    return g.db


def close_db(error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_app(app):
    app.teardown_appcontext(close_db)
