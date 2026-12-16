"""Register, login and logout."""
import re
import secrets

import pymysql
from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from db import get_db
from helpers import audit

bp = Blueprint("auth", __name__)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[a-zA-Z]{2,}$")
PHONE_RE = re.compile(r"^[6-9]\d{9}$")  # 10-digit Indian mobile number

# Used when the email is unknown, so a failed login takes the same time
# whether or not the account exists (makes guessing valid emails harder).
DUMMY_HASH = generate_password_hash("not-a-real-password")


def validate_registration(form):
    """Return a list of error messages (empty list means the form is fine)."""
    errors = []
    name = form.get("full_name", "").strip()
    email = form.get("email", "").strip().lower()
    phone = form.get("phone", "").strip()
    password = form.get("password", "")
    confirm = form.get("confirm_password", "")

    if not 2 <= len(name) <= 100:
        errors.append("Name must be 2 to 100 characters.")
    if not EMAIL_RE.match(email) or len(email) > 120:
        errors.append("Enter a valid email address.")
    if not PHONE_RE.match(phone):
        errors.append("Enter a 10-digit mobile number.")
    if len(password) < 8 or not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        errors.append("Password needs at least 8 characters, with a letter and a number.")
    if password != confirm:
        errors.append("Passwords do not match.")
    return errors


def new_account_number(cur):
    """Random 12-digit account number that is not already used."""
    while True:
        number = "5000" + "".join(secrets.choice("0123456789") for _ in range(8))
        cur.execute("SELECT 1 FROM accounts WHERE account_number = %s", (number,))
        if cur.fetchone() is None:
            return number


def new_upi_id(cur, email):
    """UPI ID from the email's first part, e.g. priya.s@minibank."""
    base = re.sub(r"[^a-z0-9.]", "", email.split("@")[0])[:40] or "user"
    upi_id = f"{base}@minibank"
    cur.execute("SELECT 1 FROM accounts WHERE upi_id = %s", (upi_id,))
    while cur.fetchone() is not None:
        upi_id = f"{base}{secrets.randbelow(10000):04d}@minibank"
        cur.execute("SELECT 1 FROM accounts WHERE upi_id = %s", (upi_id,))
    return upi_id


@bp.route("/register", methods=["GET", "POST"])
def register():
    if request.method != "POST":
        return render_template("register.html", form={})

    form = request.form
    errors = validate_registration(form)
    if errors:
        for e in errors:
            flash(e, "error")
        return render_template("register.html", form=form), 400

    email = form["email"].strip().lower()
    conn = get_db()
    try:
        with conn.cursor() as cur:
            # Create the user and their first savings account together:
            # if either insert fails, rollback() undoes both.
            cur.execute(
                "INSERT INTO users (full_name, email, phone, password_hash) "
                "VALUES (%s, %s, %s, %s)",
                (form["full_name"].strip(), email, form["phone"].strip(),
                 generate_password_hash(form["password"])),
            )
            user_id = cur.lastrowid
            cur.execute(
                "INSERT INTO accounts (user_id, account_number, upi_id) VALUES (%s, %s, %s)",
                (user_id, new_account_number(cur), new_upi_id(cur, email)),
            )
        audit(conn, user_id, "REGISTER", f"email={email}")
        conn.commit()
    except pymysql.err.IntegrityError:
        # UNIQUE constraint on email or phone
        conn.rollback()
        flash("An account with that email or phone already exists.", "error")
        return render_template("register.html", form=form), 400

    flash("Account created. Please log in.", "success")
    return redirect(url_for("auth.login"))


@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method != "POST":
        return render_template("login.html")

    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")

    conn = get_db()
    with conn.cursor() as cur:
        # %s placeholders: the driver escapes the value, so no SQL injection
        cur.execute("SELECT id, full_name, password_hash FROM users WHERE email = %s", (email,))
        user = cur.fetchone()

    password_ok = check_password_hash(user["password_hash"] if user else DUMMY_HASH, password)
    if not user or not password_ok:
        audit(conn, user["id"] if user else None, "LOGIN_FAILED", f"email={email[:100]}")
        conn.commit()
        flash("Invalid email or password.", "error")  # same message either way
        return render_template("login.html"), 401

    # New session on login so an old session id cannot be reused
    session.clear()
    session.permanent = True
    session["user_id"] = user["id"]
    session["full_name"] = user["full_name"]

    audit(conn, user["id"], "LOGIN_SUCCESS")
    conn.commit()
    return redirect(url_for("bank.dashboard"))


@bp.route("/logout", methods=["POST"])
def logout():
    user_id = session.get("user_id")
    if user_id:
        conn = get_db()
        audit(conn, user_id, "LOGOUT")
        conn.commit()
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("auth.login"))
