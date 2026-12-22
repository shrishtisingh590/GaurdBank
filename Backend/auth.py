import re
import secrets
from decimal import Decimal, InvalidOperation

import pymysql
from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from db import get_db
from helpers import audit, recent_failures
from ledger import TransferError, apply_transfer, parse_amount
from products import ADD_MONEY_DAILY_CAP, reserve_account_id

bp = Blueprint("auth", __name__)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[a-zA-Z]{2,}$")
PHONE_RE = re.compile(r"^[6-9]\d{9}$")
MAX_LOGIN_TRIES = 5
OPENING_DEPOSIT_CAP = ADD_MONEY_DAILY_CAP  # same cap as Add money


def parse_opening_deposit(raw):
    # optional opening deposit on the register form: blank or 0 is allowed, up to the cap
    raw = (raw or "").strip()
    if raw == "":
        return Decimal("0.00")
    try:
        if Decimal(raw) == 0:
            return Decimal("0.00")
    except InvalidOperation:
        raise TransferError("Enter a valid opening deposit.")
    amount = parse_amount(raw)  # rejects non-numbers, negatives, too many decimals, huge values
    if amount > OPENING_DEPOSIT_CAP:
        raise TransferError(f"Opening deposit can be at most {OPENING_DEPOSIT_CAP}.")
    return amount

# checked when email doesn't exist so the response time is the same
DUMMY_HASH = generate_password_hash("not-a-real-password")


def validate_registration(form):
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
    while True:
        number = "5000" + "".join(secrets.choice("0123456789") for _ in range(8))
        cur.execute("SELECT 1 FROM accounts WHERE account_number = %s", (number,))
        if cur.fetchone() is None:
            return number


def new_upi_id(cur, email):
    base = re.sub(r"[^a-z0-9.]", "", email.split("@")[0])[:40] or "user"
    upi_id = f"{base}@guardbank"
    cur.execute("SELECT 1 FROM accounts WHERE upi_id = %s", (upi_id,))
    while cur.fetchone() is not None:
        upi_id = f"{base}{secrets.randbelow(10000):04d}@guardbank"
        cur.execute("SELECT 1 FROM accounts WHERE upi_id = %s", (upi_id,))
    return upi_id


@bp.route("/register", methods=["GET", "POST"])
def register():
    if request.method != "POST":
        return render_template("register.html", form={})

    form = request.form
    errors = validate_registration(form)
    try:
        opening = parse_opening_deposit(form.get("opening_deposit", ""))
    except TransferError as err:
        opening = Decimal("0.00")
        errors.append(str(err))
    if errors:
        for e in errors:
            flash(e, "error")
        return render_template("register.html", form=form), 400

    email = form["email"].strip().lower()
    conn = get_db()
    try:
        with conn.cursor() as cur:
            # user + account (+ any opening deposit) are saved together or not at all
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
            account_id = cur.lastrowid
            if opening > 0:
                # the bank's reserve pays the opening deposit in through the ledger,
                # exactly like Add money. a new account with no deposit simply starts at 0.
                reserve = reserve_account_id(cur)
                if reserve is None:
                    raise TransferError("Opening deposit isn't available right now.")
                apply_transfer(cur, reserve, account_id, opening, "DEPOSIT", "Opening deposit")
        audit(conn, user_id, "REGISTER", f"email={email} opening={opening}")
        conn.commit()
    except pymysql.err.IntegrityError:
        conn.rollback()  # email or phone already used
        flash("An account with that email or phone already exists.", "error")
        return render_template("register.html", form=form), 400
    except TransferError as err:
        conn.rollback()
        flash(str(err), "error")
        return render_template("register.html", form=form), 400

    if opening > 0:
        flash(f"Account created with an opening deposit of {opening}. Please log in.", "success")
    else:
        flash("Account created. Please log in.", "success")
    return redirect(url_for("auth.login"))


@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method != "POST":
        return render_template("login.html")

    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")

    conn = get_db()
    # 5 wrong passwords for an email locks it for 15 minutes (stops brute force)
    if recent_failures(conn, "LOGIN_FAILED", details=f"email={email[:100]}") >= MAX_LOGIN_TRIES:
        flash("Too many failed attempts. Try again in 15 minutes.", "error")
        return render_template("login.html"), 429

    with conn.cursor() as cur:
        cur.execute("SELECT id, full_name, password_hash, role FROM users WHERE email = %s",
                    (email,))
        user = cur.fetchone()

    password_ok = check_password_hash(user["password_hash"] if user else DUMMY_HASH, password)
    if not user or not password_ok:
        audit(conn, user["id"] if user else None, "LOGIN_FAILED", f"email={email[:100]}")
        conn.commit()
        flash("Invalid email or password.", "error")
        return render_template("login.html"), 401

    # admins sign in on their own page (/admin/login), never here
    if user["role"] == "admin":
        audit(conn, user["id"], "LOGIN_FAILED", "admin used the customer login")
        conn.commit()
        flash("Bank staff sign in on the admin login page.", "error")
        return render_template("login.html"), 403

    # fresh session on login
    session.clear()
    session.permanent = True
    session["user_id"] = user["id"]
    session["full_name"] = user["full_name"]
    session["role"] = user["role"]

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
