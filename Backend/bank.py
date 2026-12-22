import csv
import io
import re
from datetime import date, timedelta
from decimal import Decimal

import pymysql
from flask import Blueprint, Response, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from db import get_db
from helpers import audit, login_required, recent_failures
from ledger import TransferError, parse_amount, transfer

bp = Blueprint("bank", __name__)

PIN_RE = re.compile(r"^\d{4}$")
PAN_RE = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
MAX_PIN_TRIES = 5
NO_KYC_LIMIT = Decimal("10000.00")  # max per transfer until KYC is verified


def check_pin(conn, user_id, pin):
    # raises TransferError if the PIN is wrong or locked
    if recent_failures(conn, "PIN_FAILED", user_id=user_id) >= MAX_PIN_TRIES:
        raise TransferError("Too many wrong PIN attempts. Try again in 15 minutes.")
    with conn.cursor() as cur:
        cur.execute("SELECT txn_pin_hash FROM users WHERE id = %s", (user_id,))
        pin_hash = cur.fetchone()["txn_pin_hash"]
    if not pin_hash:
        raise TransferError("Set your transaction PIN first.")
    if not check_password_hash(pin_hash, pin):
        audit(conn, user_id, "PIN_FAILED")
        conn.commit()
        raise TransferError("Wrong PIN.")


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
        cur.execute("SELECT full_name, email, kyc_status, txn_pin_hash IS NOT NULL AS has_pin "
                    "FROM users WHERE id = %s", (user_id,))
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


def send_money(txn_type, receiver_sql, receiver_value, not_found_msg, template):
    # shared by bank transfer and UPI pay
    conn = get_db()
    user_id = session["user_id"]
    accounts = get_user_accounts(conn, user_id)
    form = request.form
    try:
        amount = parse_amount(form.get("amount", ""))
        description = form.get("description", "").strip()[:140] or None

        # sender account must belong to the logged in user
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM accounts WHERE id = %s AND user_id = %s",
                        (form.get("from_account_id"), user_id))
            sender = cur.fetchone()
            cur.execute(receiver_sql, (receiver_value,))
            receiver = cur.fetchone()
        if sender is None:
            raise TransferError("Choose one of your own accounts to send from.")
        if receiver is None:
            raise TransferError(not_found_msg)
        if amount > NO_KYC_LIMIT:
            with conn.cursor() as cur:
                cur.execute("SELECT kyc_status FROM users WHERE id = %s", (user_id,))
                if cur.fetchone()["kyc_status"] != "VERIFIED":
                    raise TransferError(f"Complete KYC to send more than {NO_KYC_LIMIT}.")
        check_pin(conn, user_id, form.get("pin", ""))

        reference, status = transfer(conn, sender["id"], receiver["id"], amount,
                                     txn_type, description)
    except TransferError as err:
        conn.rollback()
        audit(conn, user_id, f"{txn_type}_FAILED", str(err))
        conn.commit()
        flash(str(err), "error")
        return render_template(template, accounts=accounts, form=form), 400

    audit(conn, user_id, f"{txn_type}_SUCCESS", f"ref={reference} amount={amount} status={status}")
    conn.commit()
    flash(f"Sent {amount} successfully. Reference: {reference}", "success")
    if status == "FLAGGED":
        flash("This transfer was flagged for review by the bank.", "error")
    return redirect(url_for("bank.dashboard"))


@bp.route("/transfer", methods=["GET", "POST"])
@login_required
def transfer_money():
    if request.method != "POST":
        accounts = get_user_accounts(get_db(), session["user_id"])
        return render_template("transfer.html", accounts=accounts, form={})
    return send_money("TRANSFER", "SELECT id FROM accounts WHERE account_number = %s",
                      request.form.get("to_account_number", "").strip(),
                      "No account with that account number.", "transfer.html")


@bp.route("/pay", methods=["GET", "POST"])
@login_required
def upi_pay():
    if request.method != "POST":
        accounts = get_user_accounts(get_db(), session["user_id"])
        return render_template("pay.html", accounts=accounts, form={})
    return send_money("UPI", "SELECT id FROM accounts WHERE upi_id = %s",
                      request.form.get("upi_id", "").strip().lower(),
                      "No account with that UPI ID.", "pay.html")


@bp.route("/pin", methods=["GET", "POST"])
@login_required
def set_pin():
    if request.method != "POST":
        return render_template("pin.html")

    conn = get_db()
    user_id = session["user_id"]
    pin = request.form.get("pin", "")
    with conn.cursor() as cur:
        cur.execute("SELECT password_hash FROM users WHERE id = %s", (user_id,))
        password_hash = cur.fetchone()["password_hash"]

    # ask for the login password again before changing the PIN
    if not check_password_hash(password_hash, request.form.get("password", "")):
        flash("Wrong password.", "error")
    elif not PIN_RE.match(pin):
        flash("PIN must be 4 digits.", "error")
    elif pin != request.form.get("confirm_pin"):
        flash("PINs do not match.", "error")
    else:
        with conn.cursor() as cur:
            cur.execute("UPDATE users SET txn_pin_hash = %s WHERE id = %s",
                        (generate_password_hash(pin), user_id))
        audit(conn, user_id, "PIN_SET")
        conn.commit()
        flash("Transaction PIN saved.", "success")
        return redirect(url_for("bank.dashboard"))
    return render_template("pin.html"), 400


@bp.route("/kyc", methods=["GET", "POST"])
@login_required
def kyc():
    conn = get_db()
    user_id = session["user_id"]
    with conn.cursor() as cur:
        cur.execute("SELECT date_of_birth, pan_number, address, kyc_status FROM users WHERE id = %s",
                    (user_id,))
        user = cur.fetchone()

    if request.method != "POST" or user["kyc_status"] == "VERIFIED":
        return render_template("kyc.html", user=user)

    form = request.form
    pan = form.get("pan_number", "").strip().upper()
    address = form.get("address", "").strip()
    try:
        dob = date.fromisoformat(form.get("date_of_birth", ""))
    except ValueError:
        dob = None
    if not PAN_RE.match(pan):
        flash("PAN should look like ABCDE1234F.", "error")
    elif not 10 <= len(address) <= 255:
        flash("Enter your full address.", "error")
    elif dob is None or not date(1900, 1, 1) < dob < date.today():
        flash("Enter a valid date of birth.", "error")
    else:
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE users SET date_of_birth = %s, pan_number = %s, address = %s, "
                    "kyc_status = 'PENDING' WHERE id = %s",
                    (dob, pan, address, user_id),
                )
            audit(conn, user_id, "KYC_SUBMITTED")
            conn.commit()
            flash("KYC details sent for review.", "success")
            return redirect(url_for("bank.dashboard"))
        except pymysql.err.IntegrityError:
            conn.rollback()
            flash("That PAN is already registered.", "error")
    return render_template("kyc.html", user=form), 400


def csv_safe(text):
    # stop Excel from running a description like =HYPERLINK(...) as a formula
    if text and text[0] in "=+-@":
        return "'" + text
    return text


@bp.route("/statement")
@login_required
def statement():
    conn = get_db()
    user_id = session["user_id"]
    accounts = get_user_accounts(conn, user_id)
    if not accounts:
        flash("You have no accounts.", "error")
        return redirect(url_for("bank.dashboard"))

    # default: first account, last 30 days
    account_id = request.args.get("account_id", type=int) or accounts[0]["id"]
    account = next((a for a in accounts if a["id"] == account_id), None)
    if account is None:
        flash("Choose one of your own accounts.", "error")
        return redirect(url_for("bank.statement"))
    try:
        end = date.fromisoformat(request.args.get("end", ""))
    except ValueError:
        end = date.today()
    try:
        start = date.fromisoformat(request.args.get("start", ""))
    except ValueError:
        start = end - timedelta(days=30)

    with conn.cursor() as cur:
        cur.execute(
            "SELECT le.created_at, le.entry_type, le.amount, le.balance_after, "
            "       t.reference, t.txn_type, t.description "
            "FROM ledger_entries le JOIN transactions t ON t.id = le.transaction_id "
            "WHERE le.account_id = %s AND le.created_at >= %s "
            "AND le.created_at < %s + INTERVAL 1 DAY "
            "ORDER BY le.id",
            (account["id"], start, end),
        )
        entries = cur.fetchall()

    if request.args.get("format") == "csv":
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(["Date", "Reference", "Type", "Description", "Debit", "Credit", "Balance"])
        for e in entries:
            debit = e["amount"] if e["entry_type"] == "DEBIT" else ""
            credit = e["amount"] if e["entry_type"] == "CREDIT" else ""
            writer.writerow([e["created_at"], e["reference"], e["txn_type"],
                             csv_safe(e["description"] or ""), debit, credit, e["balance_after"]])
        filename = f"statement_{account['account_number']}_{start}_{end}.csv"
        return Response(out.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": f"attachment; filename={filename}"})

    if request.args.get("format") == "pdf":
        pdf = build_statement_pdf(account, entries, start, end)
        filename = f"statement_{account['account_number']}_{start}_{end}.pdf"
        return Response(bytes(pdf), mimetype="application/pdf",
                        headers={"Content-Disposition": f"attachment; filename={filename}"})

    return render_template("statement.html", accounts=accounts, account=account,
                           entries=entries, start=start, end=end)


def build_statement_pdf(account, entries, start, end):
    # a plain monthly statement; core fonts are latin-1, so amounts use "INR" not the rupee sign
    from fpdf import FPDF
    from fpdf.enums import XPos, YPos

    def money(value):
        return "INR {:,.2f}".format(value)

    def line(width, height, text):
        pdf.cell(width, height, text, new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=12)
    pdf.add_page()

    pdf.set_font("Helvetica", "B", 16)
    line(0, 9, "GuardBank - Account Statement")
    pdf.set_font("Helvetica", "", 10)
    line(0, 6, f"Account {account['account_number']}  ({account['account_type']})")
    line(0, 6, f"Period: {start} to {end}")
    pdf.ln(2)

    widths = [34, 34, 22, 90, 30, 30, 32]
    headers = ["Date", "Reference", "Type", "Description", "Debit", "Credit", "Balance"]
    pdf.set_font("Helvetica", "B", 9)
    for w, h in zip(widths, headers):
        pdf.cell(w, 7, h, border=1)
    pdf.ln()

    pdf.set_font("Helvetica", "", 8)
    total_debit = total_credit = Decimal("0.00")
    if not entries:
        pdf.cell(sum(widths), 7, "No transactions in this period.", border=1,
                 new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    for e in entries:
        is_debit = e["entry_type"] == "DEBIT"
        if is_debit:
            total_debit += e["amount"]
        else:
            total_credit += e["amount"]
        desc = (e["description"] or "")[:48]
        row = [
            e["created_at"].strftime("%d %b %Y %H:%M"),
            e["reference"],
            e["txn_type"],
            desc,
            money(e["amount"]) if is_debit else "",
            money(e["amount"]) if not is_debit else "",
            money(e["balance_after"]),
        ]
        for w, value in zip(widths, row):
            pdf.cell(w, 6, value, border=1)
        pdf.ln()

    pdf.set_font("Helvetica", "B", 9)
    pdf.cell(sum(widths[:4]), 7, "Totals", border=1)
    pdf.cell(widths[4], 7, money(total_debit), border=1)
    pdf.cell(widths[5], 7, money(total_credit), border=1)
    pdf.cell(widths[6], 7, "", border=1, new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    return pdf.output()


@bp.route("/activity")
@login_required
def activity():
    conn = get_db()
    with conn.cursor() as cur:
        cur.execute(
            "SELECT action, details, ip_address, created_at FROM audit_log "
            "WHERE user_id = %s ORDER BY id DESC LIMIT 50",
            (session["user_id"],),
        )
        rows = cur.fetchall()
    return render_template("activity.html", rows=rows)
