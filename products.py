import calendar
from datetime import date
from decimal import Decimal

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

import finance
from db import get_db
from helpers import audit, login_required
from bank import check_pin, get_user_accounts
from ledger import TransferError, apply_transfer, parse_amount

bp = Blueprint("products", __name__)

# tenures offered, and the annual rate (percent) for each
TENURES = [6, 12, 24, 36]
FD_RATES = {6: Decimal("6.00"), 12: Decimal("6.50"), 24: Decimal("7.00"), 36: Decimal("7.25")}
LOAN_RATES = {6: Decimal("11.00"), 12: Decimal("11.50"), 24: Decimal("12.50"), 36: Decimal("13.00")}
MIN_PRINCIPAL = Decimal("1000.00")
MAX_LOAN = Decimal("100000.00")
RESERVE_ACCOUNT = "500000000001"  # the bank's own account, funds FD payouts and loans
ADD_MONEY_DAILY_CAP = Decimal("50000.00")  # most a user can add to one account in a day


def add_months(start, months):
    month_index = start.month - 1 + months
    year = start.year + month_index // 12
    month = month_index % 12 + 1
    day = min(start.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def reserve_account_id(cur):
    cur.execute("SELECT id FROM accounts WHERE account_number = %s", (RESERVE_ACCOUNT,))
    row = cur.fetchone()
    return row["id"] if row else None


def own_account(cur, account_id, user_id):
    cur.execute("SELECT id FROM accounts WHERE id = %s AND user_id = %s", (account_id, user_id))
    return cur.fetchone()


@bp.route("/deposits", methods=["GET", "POST"])
@login_required
def deposits():
    conn = get_db()
    user_id = session["user_id"]

    if request.method == "POST":
        form = request.form
        try:
            principal = parse_amount(form.get("amount", ""))
            tenure = int(form.get("tenure", "0"))
            interest_type = form.get("interest_type", "")
            if tenure not in FD_RATES:
                raise TransferError("Choose a valid tenure.")
            if interest_type not in ("SIMPLE", "COMPOUND"):
                raise TransferError("Choose simple or compound interest.")
            if principal < MIN_PRINCIPAL:
                raise TransferError(f"A deposit must be at least {MIN_PRINCIPAL}.")

            rate = FD_RATES[tenure]
            maturity = finance.maturity_amount(principal, rate, tenure, interest_type)
            today = date.today()
            matures = add_months(today, tenure)

            with conn.cursor() as cur:
                if own_account(cur, form.get("account_id"), user_id) is None:
                    raise TransferError("Choose one of your own accounts.")
                check_pin(conn, user_id, form.get("pin", ""))
                reserve = reserve_account_id(cur)
                # money leaves the account and is held by the bank until maturity
                apply_transfer(cur, int(form.get("account_id")), reserve, principal,
                               "FD_OPEN", "Fixed deposit opened")
                cur.execute(
                    "INSERT INTO fixed_deposits (user_id, account_id, principal, interest_rate, "
                    "interest_type, tenure_months, maturity_amount, opened_on, maturity_date) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (user_id, int(form.get("account_id")), principal, rate, interest_type,
                     tenure, maturity, today, matures),
                )
            audit(conn, user_id, "FD_OPEN", f"amount={principal} tenure={tenure} maturity={maturity}")
            conn.commit()
            flash(f"Fixed deposit opened. It matures on {matures} and pays {maturity}.", "success")
            return redirect(url_for("products.deposits"))
        except TransferError as err:
            conn.rollback()
            flash(str(err), "error")

    with conn.cursor() as cur:
        cur.execute(
            "SELECT fd.*, a.account_number FROM fixed_deposits fd "
            "JOIN accounts a ON a.id = fd.account_id "
            "WHERE fd.user_id = %s ORDER BY fd.id DESC",
            (user_id,),
        )
        fds = cur.fetchall()
    return render_template("deposits.html", accounts=get_user_accounts(conn, user_id),
                           fds=fds, rates=FD_RATES, tenures=TENURES, today=date.today())


@bp.route("/deposits/<int:fd_id>/claim", methods=["POST"])
@login_required
def claim_deposit(fd_id):
    conn = get_db()
    user_id = session["user_id"]
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM fixed_deposits WHERE id = %s AND user_id = %s FOR UPDATE",
                (fd_id, user_id),
            )
            fd = cur.fetchone()
            if fd is None:
                raise TransferError("Deposit not found.")
            if fd["status"] != "ACTIVE":
                raise TransferError("This deposit has already been paid out.")
            if date.today() < fd["maturity_date"]:
                raise TransferError(f"This deposit matures on {fd['maturity_date']}.")
            reserve = reserve_account_id(cur)
            apply_transfer(cur, reserve, fd["account_id"], fd["maturity_amount"],
                           "FD_PAYOUT", "Fixed deposit matured")
            cur.execute("UPDATE fixed_deposits SET status = 'MATURED' WHERE id = %s", (fd_id,))
        audit(conn, user_id, "FD_PAYOUT", f"fd={fd_id} amount={fd['maturity_amount']}")
        conn.commit()
        flash(f"Deposit paid out. {fd['maturity_amount']} added to your account.", "success")
    except TransferError as err:
        conn.rollback()
        flash(str(err), "error")
    return redirect(url_for("products.deposits"))


@bp.route("/loans", methods=["GET", "POST"])
@login_required
def loans():
    conn = get_db()
    user_id = session["user_id"]

    if request.method == "POST":
        form = request.form
        try:
            principal = parse_amount(form.get("amount", ""))
            tenure = int(form.get("tenure", "0"))
            if tenure not in LOAN_RATES:
                raise TransferError("Choose a valid tenure.")
            if not MIN_PRINCIPAL <= principal <= MAX_LOAN:
                raise TransferError(f"A loan must be between {MIN_PRINCIPAL} and {MAX_LOAN}.")

            rate = LOAN_RATES[tenure]
            emi = finance.emi(principal, rate, tenure)
            schedule = finance.emi_schedule(principal, rate, tenure)
            today = date.today()

            with conn.cursor() as cur:
                if own_account(cur, form.get("account_id"), user_id) is None:
                    raise TransferError("Choose one of your own accounts.")
                reserve = reserve_account_id(cur)
                # the loan amount is paid into the account
                apply_transfer(cur, reserve, int(form.get("account_id")), principal,
                               "LOAN", "Loan disbursed")
                cur.execute(
                    "INSERT INTO loans (user_id, account_id, principal, interest_rate, "
                    "tenure_months, emi_amount, outstanding, opened_on) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                    (user_id, int(form.get("account_id")), principal, rate, tenure,
                     emi, principal, today),
                )
                loan_id = cur.lastrowid
                for emi_no, amount, principal_part, interest_part, _ in schedule:
                    cur.execute(
                        "INSERT INTO loan_emis (loan_id, emi_no, due_date, amount, "
                        "principal_part, interest_part) VALUES (%s, %s, %s, %s, %s, %s)",
                        (loan_id, emi_no, add_months(today, emi_no), amount,
                         principal_part, interest_part),
                    )
            audit(conn, user_id, "LOAN_OPEN", f"amount={principal} tenure={tenure} emi={emi}")
            conn.commit()
            flash(f"Loan of {principal} paid in. EMI is {emi} a month for {tenure} months.", "success")
            return redirect(url_for("products.loans"))
        except TransferError as err:
            conn.rollback()
            flash(str(err), "error")

    with conn.cursor() as cur:
        cur.execute(
            "SELECT l.*, a.account_number FROM loans l JOIN accounts a ON a.id = l.account_id "
            "WHERE l.user_id = %s ORDER BY l.id DESC",
            (user_id,),
        )
        loan_rows = cur.fetchall()
        for loan in loan_rows:
            cur.execute(
                "SELECT emi_no, due_date, amount, principal_part, interest_part, status "
                "FROM loan_emis WHERE loan_id = %s ORDER BY emi_no",
                (loan["id"],),
            )
            loan["emis"] = cur.fetchall()
    return render_template("loans.html", accounts=get_user_accounts(conn, user_id),
                           loans=loan_rows, rates=LOAN_RATES, tenures=TENURES)


@bp.route("/loans/<int:loan_id>/pay", methods=["POST"])
@login_required
def pay_emi(loan_id):
    conn = get_db()
    user_id = session["user_id"]
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM loans WHERE id = %s AND user_id = %s FOR UPDATE",
                        (loan_id, user_id))
            loan = cur.fetchone()
            if loan is None:
                raise TransferError("Loan not found.")
            if loan["status"] != "ACTIVE":
                raise TransferError("This loan is already closed.")
            cur.execute(
                "SELECT * FROM loan_emis WHERE loan_id = %s AND status = 'PENDING' "
                "ORDER BY emi_no LIMIT 1",
                (loan_id,),
            )
            emi = cur.fetchone()
            if emi is None:
                raise TransferError("No EMIs are due on this loan.")
            check_pin(conn, user_id, request.form.get("pin", ""))
            reserve = reserve_account_id(cur)
            apply_transfer(cur, loan["account_id"], reserve, emi["amount"],
                           "EMI", f"Loan EMI {emi['emi_no']}")
            cur.execute("UPDATE loan_emis SET status = 'PAID', paid_at = NOW() WHERE id = %s",
                        (emi["id"],))
            outstanding = loan["outstanding"] - emi["principal_part"]
            cur.execute("SELECT COUNT(*) AS left_count FROM loan_emis "
                        "WHERE loan_id = %s AND status = 'PENDING'", (loan_id,))
            if cur.fetchone()["left_count"] == 0:
                cur.execute("UPDATE loans SET outstanding = 0, status = 'CLOSED' WHERE id = %s",
                            (loan_id,))
            else:
                cur.execute("UPDATE loans SET outstanding = %s WHERE id = %s",
                            (outstanding, loan_id))
        audit(conn, user_id, "EMI_PAID", f"loan={loan_id} emi={emi['emi_no']} amount={emi['amount']}")
        conn.commit()
        flash(f"EMI {emi['emi_no']} of {emi['amount']} paid.", "success")
    except TransferError as err:
        conn.rollback()
        flash(str(err), "error")
    return redirect(url_for("products.loans"))


@bp.route("/add-money", methods=["GET", "POST"])
@login_required
def add_money():
    # simulated top-up: in a real bank this money would come in by UPI, another bank or a
    # cash machine. here the bank's reserve pays it in through the ledger.
    conn = get_db()
    user_id = session["user_id"]

    if request.method == "POST":
        form = request.form
        try:
            amount = parse_amount(form.get("amount", ""))
            with conn.cursor() as cur:
                if own_account(cur, form.get("account_id"), user_id) is None:
                    raise TransferError("Choose one of your own accounts.")
                account_id = int(form.get("account_id"))
                # lock the account so two requests can't both pass the daily cap
                cur.execute("SELECT id FROM accounts WHERE id = %s FOR UPDATE", (account_id,))
                cur.execute(
                    "SELECT COALESCE(SUM(amount), 0) AS added FROM transactions "
                    "WHERE to_account_id = %s AND txn_type = 'DEPOSIT' "
                    "AND description = 'Added money' AND status = 'SUCCESS' "
                    "AND created_at >= CURDATE()",
                    (account_id,),
                )
                added_today = cur.fetchone()["added"]
                if added_today + amount > ADD_MONEY_DAILY_CAP:
                    left = ADD_MONEY_DAILY_CAP - added_today
                    raise TransferError(f"You can add up to {ADD_MONEY_DAILY_CAP} a day. "
                                        f"You can add {left} more today.")
                reserve = reserve_account_id(cur)
                if reserve is None:
                    raise TransferError("Adding money isn't available right now.")
                reference, _ = apply_transfer(cur, reserve, account_id, amount,
                                              "DEPOSIT", "Added money")
            audit(conn, user_id, "ADD_MONEY", f"ref={reference} amount={amount}")
            conn.commit()
            flash(f"Added {amount} to your account. Reference: {reference}", "success")
            return redirect(url_for("bank.dashboard"))
        except (TransferError, ValueError) as err:
            conn.rollback()
            flash(str(err) if isinstance(err, TransferError) else "Choose one of your own accounts.",
                  "error")
            return render_template("add_money.html", accounts=get_user_accounts(conn, user_id),
                                   cap=ADD_MONEY_DAILY_CAP), 400

    return render_template("add_money.html", accounts=get_user_accounts(conn, user_id),
                           cap=ADD_MONEY_DAILY_CAP)
