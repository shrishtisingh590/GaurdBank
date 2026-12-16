import secrets
from functools import wraps

from flask import abort, flash, redirect, request, session, url_for


# redirect to login page if not logged in
def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            flash("Please log in first.", "error")
            return redirect(url_for("auth.login"))
        return view(*args, **kwargs)
    return wrapped


# random token stored in session and added to every form
def get_csrf_token():
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_hex(16)
    return session["_csrf"]


# block POST requests without the right token (CSRF protection)
def check_csrf():
    sent = request.form.get("csrf_token", "")
    expected = session.get("_csrf", "")
    if not expected or not secrets.compare_digest(sent, expected):
        abort(400, "Invalid or missing CSRF token")


def audit(conn, user_id, action, details=None):
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO audit_log (user_id, action, details, ip_address) "
            "VALUES (%s, %s, %s, %s)",
            (user_id, action, details, request.remote_addr),
        )
