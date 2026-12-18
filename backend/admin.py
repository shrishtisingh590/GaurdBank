from functools import wraps

from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for

from db import get_db
from helpers import audit, login_required

bp = Blueprint("admin", __name__, url_prefix="/admin")


def admin_required(view):
    @wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        if session.get("role") != "admin":
            abort(403)
        return view(*args, **kwargs)
    return wrapped


@bp.route("/")
@admin_required
def home():
    conn = get_db()
    with conn.cursor() as cur:
        cur.execute(
            "SELECT t.id, t.reference, t.txn_type, t.amount, t.flag_reason, t.created_at, "
            "       fa.account_number AS from_acc, ta.account_number AS to_acc "
            "FROM transactions t "
            "LEFT JOIN accounts fa ON fa.id = t.from_account_id "
            "LEFT JOIN accounts ta ON ta.id = t.to_account_id "
            "WHERE t.status = 'FLAGGED' ORDER BY t.id DESC LIMIT 20"
        )
        flagged = cur.fetchall()
        cur.execute(
            "SELECT id, full_name, email, pan_number, date_of_birth, address FROM users "
            "WHERE kyc_status = 'PENDING' AND pan_number IS NOT NULL ORDER BY id"
        )
        kyc_queue = cur.fetchall()
        cur.execute(
            "SELECT a.created_at, a.action, a.details, a.ip_address, u.email "
            "FROM audit_log a LEFT JOIN users u ON u.id = a.user_id "
            "ORDER BY a.id DESC LIMIT 50"
        )
        logs = cur.fetchall()
    return render_template("admin.html", flagged=flagged, kyc_queue=kyc_queue, logs=logs)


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
    audit(conn, session["user_id"], f"KYC_{decision}", f"user_id={user_id}")
    conn.commit()
    flash(f"KYC marked {decision}.", "success")
    return redirect(url_for("admin.home"))


@bp.route("/flagged/<int:txn_id>/clear", methods=["POST"])
@admin_required
def clear_flag(txn_id):
    conn = get_db()
    with conn.cursor() as cur:
        cur.execute("UPDATE transactions SET status = 'SUCCESS' WHERE id = %s AND status = 'FLAGGED'",
                    (txn_id,))
    audit(conn, session["user_id"], "FLAG_CLEARED", f"txn_id={txn_id}")
    conn.commit()
    flash("Transaction marked as reviewed.", "success")
    return redirect(url_for("admin.home"))
