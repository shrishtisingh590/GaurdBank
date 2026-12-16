from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from db import get_db
from helpers import audit, login_required
from ledger import TransferError, parse_amount, transfer

bp = Blueprint("bank", __name__)


def get_user_accounts(conn, user_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, account_number, account_type, upi_id, balance, status "
            "FROM accounts WHERE user_id = %s ORDER BY id",
            (user_id,),
        )
        return cur.fetchall()


@bp.route("/dashboard")
@login_required
def dashboard():
    conn = get_db()
    user_id = session["user_id"]
    with conn.cursor() as cur:
        cur.execute("SELECT full_name, email, kyc_status FROM users WHERE id = %s", (user_id,))
        user = cur.fetchone()
        cur.execute(
            "SELECT le.created_at, le.entry_type, le.amount, le.balance_after, "
            "       a.account_number, t.reference, t.txn_type, t.description "
            "FROM ledger_entries le "
            "JOIN accounts a ON a.id = le.account_id "
            "JOIN transactions t ON t.id = le.transaction_id "
            "WHERE a.user_id = %s "
            "ORDER BY le.id DESC LIMIT 10",
            (user_id,),
        )
        entries = cur.fetchall()
    return render_template("dashboard.html", user=user,
                           accounts=get_user_accounts(conn, user_id), entries=entries)


@bp.route("/transfer", methods=["GET", "POST"])
@login_required
def transfer_money():
    conn = get_db()
    user_id = session["user_id"]
    accounts = get_user_accounts(conn, user_id)

    if request.method != "POST":
        return render_template("transfer.html", accounts=accounts, form={})

    form = request.form
    try:
        amount = parse_amount(form.get("amount", ""))
        description = form.get("description", "").strip()[:140] or None

        # sender account must belong to the logged in user
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM accounts WHERE id = %s AND user_id = %s",
                        (form.get("from_account_id"), user_id))
            sender = cur.fetchone()
            cur.execute("SELECT id FROM accounts WHERE account_number = %s",
                        (form.get("to_account_number", "").strip(),))
            receiver = cur.fetchone()
        if sender is None:
            raise TransferError("Choose one of your own accounts to send from.")
        if receiver is None:
            raise TransferError("No account with that account number.")

        reference, status = transfer(conn, sender["id"], receiver["id"], amount,
                                     "TRANSFER", description)
    except TransferError as err:
        conn.rollback()
        audit(conn, user_id, "TRANSFER_FAILED", str(err))
        conn.commit()
        flash(str(err), "error")
        return render_template("transfer.html", accounts=accounts, form=form), 400

    audit(conn, user_id, "TRANSFER_SUCCESS", f"ref={reference} amount={amount} status={status}")
    conn.commit()
    flash(f"Sent {amount} successfully. Reference: {reference}", "success")
    if status == "FLAGGED":
        flash("This transfer was flagged for review by the bank.", "error")
    return redirect(url_for("bank.dashboard"))
