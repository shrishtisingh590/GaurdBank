"""Settings for the app, read from the .env file (never hard-coded)."""
import os

from dotenv import load_dotenv

# Reads key=value pairs from .env into environment variables
load_dotenv()


class Config:
    SECRET_KEY = os.getenv("SECRET_KEY")

    DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
    DB_PORT = int(os.getenv("DB_PORT", "3306"))
    DB_USER = os.getenv("DB_USER", "minibank_user")
    DB_PASSWORD = os.getenv("DB_PASSWORD", "")
    DB_NAME = os.getenv("DB_NAME", "minibank")

    # Session cookie settings
    SESSION_COOKIE_HTTPONLY = True      # JavaScript cannot read the cookie
    SESSION_COOKIE_SAMESITE = "Lax"     # cookie not sent on most cross-site requests
    PERMANENT_SESSION_LIFETIME = 30 * 60  # log out after 30 minutes
