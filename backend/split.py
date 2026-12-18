from decimal import Decimal, ROUND_DOWN

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from db import get_db
from helpers import audit, login_required
from bank import check_pin, get_user_accounts
from ledger import TransferError, apply_transfer, parse_amount
from products import own_account

bp = Blueprint("split", __name__)


def parse_identifiers(raw):
    """Pull UPI IDs or account numbers out of the box (commas or new lines)."""
    parts = []
    for chunk in raw.replace(",", "\n").splitlines():
        value = chunk.strip()
        if value:
            parts.append(value)
    # keep the order people typed, but drop repeats
    seen = set()
    cleaned = []
    for value in parts:
        key = value.lower()
        if key not in seen:
            seen.add(key)
            cleaned.append(value)
    return cleaned


def own_collect_account(cur, raw, user_id):
    """Resolve the collector's UPI ID (or account number) to one of their OWN accounts.
    The user_id check means a split can only ever collect into the signed-in user's account."""
    value = (raw or "").strip()
    if not value:
        raise TransferError("Enter your UPI ID to collect into.")
    cur.execute(
        "SELECT id FROM accounts WHERE (upi_id = %s OR account_number = %s) AND user_id = %s",
        (value, value, user_id),
    )
    row = cur.fetchone()
    if row is None:
        raise TransferError("That UPI ID is not one of your own accounts.")
    return row["id"]


def resolve_participants(cur, identifiers, creator_id):
    """Turn each UPI ID / account number into a customer, or report what failed."""
    found = {}
    unknown = []
    for value in identifiers:
        cur.execute(
            "SELECT a.user_id, u.full_name FROM accounts a JOIN users u ON u.id = a.user_id "
            "WHERE (a.upi_id = %s OR a.account_number = %s) AND u.role = 'customer'",
            (value, value),
        )
        row = cur.fetchone()
        if row is None:
            unknown.append(value)
        elif row["user_id"] == creator_id:
            raise TransferError("You cannot add your own account to the split.")
        else:
            found[row["user_id"]] = row["full_name"]
    if unknown:
        raise TransferError("No account found for: " + ", ".join(unknown))
    return found


def bills_i_created(cur, user_id):
    cur.execute(
        "SELECT * FROM bills WHERE creator_user_id = %s ORDER BY id DESC",
        (user_id,),
    )
    bills = cur.fetchall()
    for bill in bills:
        cur.execute(
            "SELECT s.*, u.full_name AS debtor_name FROM bill_shares s "
            "JOIN users u ON u.id = s.debtor_user_id WHERE s.bill_id = %s ORDER BY u.full_name",
            (bill["id"],),
        )
        bill["shares"] = cur.fetchall()
    return bills


def what_i_owe(cur, user_id):
    cur.execute(
        "SELECT s.id AS share_id, s.amount, s.status, s.reminded_at, s.reminder_count, "
        "       b.id AS bill_id, b.description, cu.full_name AS creator_name "
        "FROM bill_shares s JOIN bills b ON b.id = s.bill_id "
        "JOIN users cu ON cu.id = b.creator_user_id "
        "WHERE s.debtor_user_id = %s ORDER BY s.status, s.id DESC",
        (user_id,),
    )
    return cur.fetchall()


def render_split(conn, user_id, status=200):
    with conn.cursor() as cur:
        page = render_template(
            "split.html",
            accounts=get_user_accounts(conn, user_id),
            created=bills_i_created(cur, user_id),
            owed=what_i_owe(cur, user_id),
        )
    return page, status


@bp.route("/split")
@login_required
def split_bills():
    conn = get_db()
    page, _ = render_split(conn, session["user_id"])
    return page


@bp.route("/split", methods=["POST"])
@login_required
def create_bill():
    conn = get_db()
    user_id = session["user_id"]
    form = request.form
    try:
        description = form.get("description", "").strip()[:140]
        if not description:
            raise TransferError("Give the bill a short description.")
        total = parse_amount(form.get("amount", ""))

        # who it is split with: UPI IDs or account numbers typed into the box
        identifiers = parse_identifiers(form.get("participants", ""))
        if not identifiers:
            raise TransferError("Enter the UPI IDs or account numbers to split with.")

        with conn.cursor() as cur:
            receive_account_id = own_collect_account(cur, form.get("collect_id", ""), user_id)

            people = resolve_participants(cur, identifiers, user_id)
            chosen = list(people)
            if not chosen:
                raise TransferError("Enter at least one person to split with.")

            # split the total equally; each other person owes an equal share and the
            # creator covers any rounding remainder (so the shares never add up to more).
            heads = len(chosen) + 1
            share = (total / heads).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
            if share <= 0:
                raise TransferError("That total is too small to split this many ways.")

            cur.execute(
                "INSERT INTO bills (creator_user_id, receive_account_id, description, total_amount) "
                "VALUES (%s, %s, %s, %s)",
                (user_id, receive_account_id, description, total),
            )
            bill_id = cur.lastrowid
            for pid in chosen:
                cur.execute(
                    "INSERT INTO bill_shares (bill_id, debtor_user_id, amount) VALUES (%s, %s, %s)",
                    (bill_id, pid, share),
                )
        audit(conn, user_id, "BILL_CREATE",
              f"bill={bill_id} total={total} heads={heads} share={share}")
        conn.commit()
        flash(f"Split '{description}' created. Each of {len(chosen)} people owes you {share}.",
              "success")
        return redirect(url_for("split.split_bills"))
    except TransferError as err:
        conn.rollback()
        flash(str(err), "error")
        page, status = render_split(conn, user_id, 400)
        return page, status


@bp.route("/split/<int:share_id>/pay", methods=["POST"])
@login_required
def pay_share(share_id):
    conn = get_db()
    user_id = session["user_id"]
    try:
        with conn.cursor() as cur:
            # only the person who owes this share, and only while it is unpaid
            cur.execute(
                "SELECT s.*, b.description, b.receive_account_id, b.status AS bill_status "
                "FROM bill_shares s JOIN bills b ON b.id = s.bill_id "
                "WHERE s.id = %s AND s.debtor_user_id = %s FOR UPDATE",
                (share_id, user_id),
            )
            share = cur.fetchone()
            if share is None:
                raise TransferError("That bill share was not found.")
            if share["status"] == "PAID":
                raise TransferError("You have already paid this share.")
            if own_account(cur, request.form.get("from_account_id"), user_id) is None:
                raise TransferError("Choose one of your own accounts to pay from.")
            from_account_id = int(request.form.get("from_account_id"))
            check_pin(conn, user_id, request.form.get("pin", ""))
            reference, _ = apply_transfer(cur, from_account_id, share["receive_account_id"],
                                          share["amount"], "TRANSFER",
                                          f"Bill: {share['description']}"[:140])
            cur.execute(
                "UPDATE bill_shares SET status = 'PAID', reference = %s, paid_at = NOW() "
                "WHERE id = %s",
                (reference, share_id),
            )
            # settle the bill once every share is paid
            cur.execute("SELECT COUNT(*) AS left_count FROM bill_shares "
                        "WHERE bill_id = %s AND status = 'UNPAID'", (share["bill_id"],))
            if cur.fetchone()["left_count"] == 0:
                cur.execute("UPDATE bills SET status = 'SETTLED' WHERE id = %s", (share["bill_id"],))
        audit(conn, user_id, "BILL_PAY",
              f"share={share_id} ref={reference} amount={share['amount']}")
        conn.commit()
        flash(f"Paid {share['amount']} towards '{share['description']}'. Reference: {reference}",
              "success")
    except TransferError as err:
        conn.rollback()
        flash(str(err), "error")
    return redirect(url_for("split.split_bills"))


@bp.route("/split/share/<int:share_id>/remind", methods=["POST"])
@login_required
def remind_share(share_id):
    conn = get_db()
    user_id = session["user_id"]
    try:
        with conn.cursor() as cur:
            # only the bill's creator can nudge, and only an unpaid share
            cur.execute(
                "SELECT s.id, s.status, u.full_name AS debtor_name FROM bill_shares s "
                "JOIN bills b ON b.id = s.bill_id JOIN users u ON u.id = s.debtor_user_id "
                "WHERE s.id = %s AND b.creator_user_id = %s",
                (share_id, user_id),
            )
            share = cur.fetchone()
            if share is None:
                raise TransferError("That bill share was not found.")
            if share["status"] == "PAID":
                raise TransferError("That share is already paid.")
            cur.execute(
                "UPDATE bill_shares SET reminded_at = NOW(), reminder_count = reminder_count + 1 "
                "WHERE id = %s",
                (share_id,),
            )
        audit(conn, user_id, "BILL_REMIND", f"share={share_id}")
        conn.commit()
        flash(f"Reminder sent to {share['debtor_name']}.", "success")
    except TransferError as err:
        conn.rollback()
        flash(str(err), "error")
    return redirect(url_for("split.split_bills"))
