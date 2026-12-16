"""Small helpers shared by the routes: login check, CSRF token, audit log."""
import secrets
from functools import wraps

from flask import abort, flash, redirect, request, session, url_for


def login_required(view):
    """Decorator: send the user to the login page if they are not logged in."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            flash("Please log in first.", "error")
            return redirect(url_for("auth.login"))
        return view(*args, **kwargs)
    return wrapped


def get_csrf_token():
    """One random token per session, put into every form as a hidden field."""
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_hex(16)
    return session["_csrf"]


def check_csrf():
    """Reject a POST whose form token does not match the one in the session.

    This stops another website from making the browser submit our forms
    (cross-site request forgery).
    """
    sent = request.form.get("csrf_token", "")
    expected = session.get("_csrf", "")
    if not expected or not secrets.compare_digest(sent, expected):
        abort(400, "Invalid or missing CSRF token")


def audit(conn, user_id, action, details=None):
    """Write one row to audit_log. The caller decides when to commit."""
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO audit_log (user_id, action, details, ip_address) "
            "VALUES (%s, %s, %s, %s)",
            (user_id, action, details, request.remote_addr),
        )
