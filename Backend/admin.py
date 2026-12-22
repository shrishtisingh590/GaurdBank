import time
from functools import wraps

from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash

from auth import DUMMY_HASH, MAX_LOGIN_TRIES
from db import get_db
from fraud import FLAG_SCORE, RULE_POINTS, risk_level
from helpers import audit, recent_failures
from ledger import TransferError, apply_transfer

bp = Blueprint("admin", __name__, url_prefix="/admin")

ADMIN_IDLE_MINUTES = 15  # admin sessions end sooner than customer ones
RISKY_DAYS = 30          # window for the rule chart and the riskiest accounts


def record_action(conn, action, target_type, target_id=None, note=None):
    # every admin action goes in admin_actions: who did what, to which record, and when
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO admin_actions (admin_id, action, target_type, target_id, note, ip_address) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (session["user_id"], action, target_type, target_id, note, request.remote_addr),
        )


def reason_from_form():
    # approve, reverse, freeze and unfreeze all need a short reason for the log
    note = request.form.get("note", "").strip()[:255]
    if len(note) < 3:
        raise TransferError("Add a short reason so it shows in the audit log.")
    return note


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            flash("Please log in as an admin first.", "error")
            return redirect(url_for("admin.login"))
        if session.get("role") != "admin":
            abort(403)  # a logged in customer can never open admin pages
        if time.time() - session.get("admin_seen", 0) > ADMIN_IDLE_MINUTES * 60:
            session.clear()
            flash("Your admin session timed out. Please log in again.", "error")
            return redirect(url_for("admin.login"))
        session["admin_seen"] = time.time()
        return view(*args, **kwargs)
    return wrapped


@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method != "POST":
        return render_template("admin_login.html")

    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    conn = get_db()
    if recent_failures(conn, "ADMIN_LOGIN_FAILED", details=f"email={email[:100]}") >= MAX_LOGIN_TRIES:
        flash("Too many failed attempts. Try again in 15 minutes.", "error")
        return render_template("admin_login.html"), 429

    with conn.cursor() as cur:
        cur.execute("SELECT id, full_name, password_hash, role FROM users WHERE email = %s",
                    (email,))
        user = cur.fetchone()
    password_ok = check_password_hash(user["password_hash"] if user else DUMMY_HASH, password)

    # a customer gets the same message as a wrong password, so this page
    # doesn't tell anyone which emails belong to admins
    if not user or not password_ok or user["role"] != "admin":
        audit(conn, user["id"] if user else None, "ADMIN_LOGIN_FAILED", f"email={email[:100]}")
        conn.commit()
        flash("Invalid email or password.", "error")
        return render_template("admin_login.html"), 401

    session.clear()
    session.permanent = True
    session["user_id"] = user["id"]
    session["full_name"] = user["full_name"]
    session["role"] = "admin"
    session["admin_seen"] = time.time()
    audit(conn, user["id"], "ADMIN_LOGIN")
    record_action(conn, "LOGIN", "SESSION")
    conn.commit()
    return redirect(url_for("admin.home"))


@bp.route("/logout", methods=["POST"])
def logout():
    if session.get("role") == "admin":
        conn = get_db()
        audit(conn, session["user_id"], "ADMIN_LOGOUT")
        record_action(conn, "LOGOUT", "SESSION")
        conn.commit()
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("admin.login"))


@bp.route("/")
@admin_required
def home():
    conn = get_db()
    with conn.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) AS payments, "
            "       COALESCE(SUM(risk_score >= %s), 0) AS flagged, "
            "       COALESCE(AVG(risk_score), 0) AS avg_score "
            "FROM transactions WHERE txn_type IN ('TRANSFER', 'UPI') AND created_at >= CURDATE()",
            (FLAG_SCORE,),
        )
        today = cur.fetchone()
        cur.execute("SELECT COUNT(*) AS n, COALESCE(SUM(amount), 0) AS amount "
                    "FROM transactions WHERE status = 'FLAGGED'")
        waiting = cur.fetchone()
        cur.execute("SELECT COUNT(*) AS n FROM accounts WHERE status = 'FROZEN'")
        frozen_count = cur.fetchone()["n"]

        # the review queue: flagged payments, riskiest first
        cur.execute(
            "SELECT t.id, t.reference, t.txn_type, t.amount, t.flag_reason, t.risk_score, "
            "       t.created_at, fa.account_number AS from_acc, ta.account_number AS to_acc, "
            "       fa.id AS from_id, fa.status AS from_status "
            "FROM transactions t "
            "LEFT JOIN accounts fa ON fa.id = t.from_account_id "
            "LEFT JOIN accounts ta ON ta.id = t.to_account_id "
            "WHERE t.status = 'FLAGGED' ORDER BY t.risk_score DESC, t.id DESC LIMIT 25"
        )
        queue = cur.fetchall()

        # which rules fire most (a payment can match more than one)
        cur.execute(
            "SELECT flag_reason FROM transactions WHERE flag_reason IS NOT NULL "
            "AND created_at >= NOW() - INTERVAL %s DAY",
            (RISKY_DAYS,),
        )
        counts = dict.fromkeys(RULE_POINTS, 0)
        for row in cur.fetchall():
            for reason in row["flag_reason"].split(", "):
                counts[reason] = counts.get(reason, 0) + 1
        top = max(counts.values()) or 1
        rules = [{"name": name, "count": n, "points": RULE_POINTS.get(name, 0),
                  "width": round(n * 100 / top)} for name, n in counts.items()]
        rules.sort(key=lambda r: -r["count"])

        # accounts sending the riskiest payments
        cur.execute(
            "SELECT a.id, a.account_number, a.status, u.full_name, "
            "       MAX(t.risk_score) AS top_score, SUM(t.risk_score >= %s) AS flagged, "
            "       COUNT(*) AS payments "
            "FROM transactions t JOIN accounts a ON a.id = t.from_account_id "
            "JOIN users u ON u.id = a.user_id "
            "WHERE t.txn_type IN ('TRANSFER', 'UPI') AND t.risk_score > 0 "
            "AND t.created_at >= NOW() - INTERVAL %s DAY "
            "GROUP BY a.id, a.account_number, a.status, u.full_name "
            "ORDER BY top_score DESC, flagged DESC LIMIT 5",
            (FLAG_SCORE, RISKY_DAYS),
        )
        risky = cur.fetchall()

        cur.execute(
            "SELECT a.id, a.account_number, u.full_name, u.email FROM accounts a "
            "JOIN users u ON u.id = a.user_id WHERE a.status = 'FROZEN' ORDER BY a.id"
        )
        frozen = cur.fetchall()

    flag_rate = round(today["flagged"] * 100 / today["payments"]) if today["payments"] else 0
    return render_template("admin.html", today=today, flag_rate=flag_rate, waiting=waiting,
                           frozen_count=frozen_count, queue=queue, rules=rules, risky=risky,
                           frozen=frozen, risk_level=risk_level, flag_score=FLAG_SCORE,
                           days=RISKY_DAYS)


@bp.route("/flagged/<int:txn_id>/approve", methods=["POST"])
@admin_required
def approve(txn_id):
    conn = get_db()
    try:
        note = reason_from_form()
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE transactions SET status = 'SUCCESS', reviewed_by = %s, reviewed_at = NOW() "
                "WHERE id = %s AND status = 'FLAGGED'",
                (session["user_id"], txn_id),
            )
            if cur.rowcount != 1:
                raise TransferError("That payment is not waiting for review.")
        record_action(conn, "APPROVE_TXN", "TRANSACTION", txn_id, note)
        conn.commit()
    except TransferError as err:
        conn.rollback()
        flash(str(err), "error")
        return redirect(url_for("admin.home"))
    flash("Payment approved.", "success")
    return redirect(url_for("admin.home"))


@bp.route("/flagged/<int:txn_id>/reverse", methods=["POST"])
@admin_required
def reverse(txn_id):
    # send a flagged payment back: the receiver pays the same amount back to the sender
    # through the ledger, and the original payment is marked REVERSED. all or nothing.
    conn = get_db()
    try:
        note = reason_from_form()
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, reference, from_account_id, to_account_id, amount FROM transactions "
                "WHERE id = %s AND status = 'FLAGGED' AND txn_type IN ('TRANSFER', 'UPI') FOR UPDATE",
                (txn_id,),
            )
            txn = cur.fetchone()
            if txn is None:
                raise TransferError("That payment is not waiting for review.")
            cur.execute("SELECT balance FROM accounts WHERE id = %s", (txn["to_account_id"],))
            if cur.fetchone()["balance"] < txn["amount"]:
                raise TransferError("The receiver no longer has enough money to send it back. "
                                    "Freeze their account and follow up.")
            reference, _ = apply_transfer(cur, txn["to_account_id"], txn["from_account_id"],
                                          txn["amount"], "REVERSAL",
                                          f"Reversal of {txn['reference']}")
            cur.execute(
                "UPDATE transactions SET status = 'REVERSED', reviewed_by = %s, reviewed_at = NOW() "
                "WHERE id = %s",
                (session["user_id"], txn_id),
            )
        record_action(conn, "REVERSE_TXN", "TRANSACTION", txn_id, f"{note} (refund {reference})")
        conn.commit()
    except TransferError as err:
        conn.rollback()
        flash(str(err), "error")
        return redirect(url_for("admin.home"))
    flash(f"Payment reversed. Refund reference: {reference}", "success")
    return redirect(url_for("admin.home"))


def set_account_status(new_status, action):
    conn = get_db()
    number = request.form.get("account_number", "").strip()
    try:
        note = reason_from_form()
        old_status = "ACTIVE" if new_status == "FROZEN" else "FROZEN"
        with conn.cursor() as cur:
            cur.execute(
                "SELECT a.id, a.status, u.role FROM accounts a JOIN users u ON u.id = a.user_id "
                "WHERE a.account_number = %s FOR UPDATE",
                (number,),
            )
            account = cur.fetchone()
            if account is None:
                raise TransferError("No account with that account number.")
            if account["role"] == "admin":
                raise TransferError("The bank's own reserve account cannot be frozen.")
            if account["status"] != old_status:
                raise TransferError(f"That account is {account['status'].lower()}, "
                                    f"not {old_status.lower()}.")
            cur.execute("UPDATE accounts SET status = %s WHERE id = %s",
                        (new_status, account["id"]))
        record_action(conn, action, "ACCOUNT", account["id"], f"{number}: {note}")
        conn.commit()
    except TransferError as err:
        conn.rollback()
        flash(str(err), "error")
        return redirect(url_for("admin.home"))
    flash(f"Account {number} is now {new_status.lower()}.", "success")
    return redirect(url_for("admin.home"))


@bp.route("/accounts/freeze", methods=["POST"])
@admin_required
def freeze():
    return set_account_status("FROZEN", "FREEZE_ACCOUNT")


@bp.route("/accounts/unfreeze", methods=["POST"])
@admin_required
def unfreeze():
    return set_account_status("ACTIVE", "UNFREEZE_ACCOUNT")


@bp.route("/kyc")
@admin_required
def kyc():
    conn = get_db()
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, full_name, email, pan_number, date_of_birth, address FROM users "
            "WHERE kyc_status = 'PENDING' AND pan_number IS NOT NULL ORDER BY id"
        )
        kyc_queue = cur.fetchall()
    return render_template("admin_kyc.html", kyc_queue=kyc_queue)


@bp.route("/kyc/<int:user_id>", methods=["POST"])
@admin_required
def review_kyc(user_id):
    decision = request.form.get("decision")
    if decision not in ("VERIFIED", "REJECTED"):
        abort(400)
    conn = get_db()
    with conn.cursor() as cur:
        cur.execute("UPDATE users SET kyc_status = %s WHERE id = %s AND kyc_status = 'PENDING'",
                    (decision, user_id))
        changed = cur.rowcount == 1
    if changed:
        record_action(conn, f"KYC_{decision}", "USER", user_id)
    conn.commit()
    flash(f"KYC marked {decision}." if changed else "That KYC was already reviewed.",
          "success" if changed else "error")
    return redirect(url_for("admin.kyc"))


@bp.route("/audit")
@admin_required
def audit_log():
    conn = get_db()
    with conn.cursor() as cur:
        cur.execute(
            "SELECT a.created_at, a.action, a.target_type, a.target_id, a.note, a.ip_address, "
            "       u.email AS admin_email "
            "FROM admin_actions a JOIN users u ON u.id = a.admin_id "
            "ORDER BY a.id DESC LIMIT 100"
        )
        actions = cur.fetchall()
        cur.execute(
            "SELECT a.created_at, a.action, a.details, a.ip_address, u.email "
            "FROM audit_log a LEFT JOIN users u ON u.id = a.user_id "
            "ORDER BY a.id DESC LIMIT 50"
        )
        logs = cur.fetchall()
    return render_template("admin_audit.html", actions=actions, logs=logs)
