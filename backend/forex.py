from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from db import get_db
from helpers import audit, login_required
from bank import check_pin, get_user_accounts
from ledger import TransferError, apply_transfer
from products import own_account, reserve_account_id

bp = Blueprint("forex", __name__)

INR = Decimal("0.01")
UNITS = Decimal("0.0001")
MAX_UNITS = Decimal("1000000")


def parse_units(text):
    # how many units of a foreign currency to buy or sell
    try:
        units = Decimal(str(text).strip())
    except (InvalidOperation, ValueError):
        raise TransferError("Enter a valid amount.")
    if not units.is_finite():
        raise TransferError("Enter a valid amount.")
    if units != units.quantize(UNITS):
        raise TransferError("Amount can have at most 4 decimal places.")
    if units <= 0:
        raise TransferError("Amount must be more than zero.")
    if units > MAX_UNITS:
        raise TransferError("That amount is too large.")
    return units.quantize(UNITS)


def buy_rate(rate, margin):
    # the bank sells foreign currency a little above the mid rate
    return rate * (1 + margin / 100)


def sell_rate(rate, margin):
    # the bank buys it back a little below the mid rate
    return rate * (1 - margin / 100)


def cost_to_buy(units, rate, margin):
    return (units * buy_rate(rate, margin)).quantize(INR, rounding=ROUND_HALF_UP)


def proceeds_from_sell(units, rate, margin):
    return (units * sell_rate(rate, margin)).quantize(INR, rounding=ROUND_HALF_UP)


def get_rate(cur, code):
    cur.execute("SELECT code, name, rate_inr, margin_percent FROM fx_rates WHERE code = %s", (code,))
    return cur.fetchone()


def list_rates(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT code, name, rate_inr, margin_percent FROM fx_rates ORDER BY code")
        rates = cur.fetchall()
    for r in rates:
        r["buy"] = buy_rate(r["rate_inr"], r["margin_percent"]).quantize(Decimal("0.0001"))
        r["sell"] = sell_rate(r["rate_inr"], r["margin_percent"]).quantize(Decimal("0.0001"))
    return rates


def list_holdings(conn, user_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT h.code, h.units, r.name, r.rate_inr, r.margin_percent "
            "FROM fx_holdings h JOIN fx_rates r ON r.code = h.code "
            "WHERE h.user_id = %s AND h.units > 0 ORDER BY h.code",
            (user_id,),
        )
        holdings = cur.fetchall()
    for h in holdings:
        h["value_inr"] = proceeds_from_sell(h["units"], h["rate_inr"], h["margin_percent"])
    return holdings


def render_exchange(conn, user_id, status=200):
    return render_template("exchange.html",
                           accounts=get_user_accounts(conn, user_id),
                           rates=list_rates(conn),
                           holdings=list_holdings(conn, user_id)), status


@bp.route("/exchange")
@login_required
def exchange():
    conn = get_db()
    page, _ = render_exchange(conn, session["user_id"])
    return page


@bp.route("/exchange/buy", methods=["POST"])
@login_required
def buy():
    conn = get_db()
    user_id = session["user_id"]
    form = request.form
    try:
        code = form.get("code", "").strip().upper()
        units = parse_units(form.get("units", ""))
        with conn.cursor() as cur:
            if own_account(cur, form.get("account_id"), user_id) is None:
                raise TransferError("Choose one of your own accounts.")
            account_id = int(form.get("account_id"))
            rate = get_rate(cur, code)
            if rate is None:
                raise TransferError("Choose a currency from the list.")
            cost = cost_to_buy(units, rate["rate_inr"], rate["margin_percent"])
            if cost <= 0:
                raise TransferError("That amount is too small to exchange.")
            check_pin(conn, user_id, form.get("pin", ""))
            reserve = reserve_account_id(cur)
            if reserve is None:
                raise TransferError("Currency exchange isn't available right now.")
            # pay the INR to the bank's reserve, then credit the foreign units to the holding
            reference, _ = apply_transfer(cur, account_id, reserve, cost,
                                          "FX_BUY", f"Bought {units} {code}")
            cur.execute(
                "INSERT INTO fx_holdings (user_id, code, units) VALUES (%s, %s, %s) "
                "ON DUPLICATE KEY UPDATE units = units + VALUES(units)",
                (user_id, code, units),
            )
        audit(conn, user_id, "FX_BUY", f"ref={reference} units={units} {code} cost={cost}")
        conn.commit()
        flash(f"Bought {units} {code} for {cost}. Reference: {reference}", "success")
        return redirect(url_for("forex.exchange"))
    except TransferError as err:
        conn.rollback()
        flash(str(err), "error")
        page, status = render_exchange(conn, user_id, 400)
        return page, status


@bp.route("/exchange/sell", methods=["POST"])
@login_required
def sell():
    conn = get_db()
    user_id = session["user_id"]
    form = request.form
    try:
        code = form.get("code", "").strip().upper()
        units = parse_units(form.get("units", ""))
        with conn.cursor() as cur:
            if own_account(cur, form.get("account_id"), user_id) is None:
                raise TransferError("Choose one of your own accounts.")
            account_id = int(form.get("account_id"))
            rate = get_rate(cur, code)
            if rate is None:
                raise TransferError("Choose a currency you hold.")
            # lock the holding so two sells can't both spend the same units
            cur.execute("SELECT units FROM fx_holdings WHERE user_id = %s AND code = %s FOR UPDATE",
                        (user_id, code))
            held = cur.fetchone()
            if held is None or held["units"] < units:
                have = held["units"] if held else Decimal("0")
                raise TransferError(f"You only have {have} {code} to sell.")
            proceeds = proceeds_from_sell(units, rate["rate_inr"], rate["margin_percent"])
            if proceeds <= 0:
                raise TransferError("That amount is too small to exchange.")
            reserve = reserve_account_id(cur)
            if reserve is None:
                raise TransferError("Currency exchange isn't available right now.")
            reference, _ = apply_transfer(cur, reserve, account_id, proceeds,
                                          "FX_SELL", f"Sold {units} {code}")
            cur.execute("UPDATE fx_holdings SET units = units - %s WHERE user_id = %s AND code = %s",
                        (units, user_id, code))
        audit(conn, user_id, "FX_SELL", f"ref={reference} units={units} {code} proceeds={proceeds}")
        conn.commit()
        flash(f"Sold {units} {code} for {proceeds}. Reference: {reference}", "success")
        return redirect(url_for("forex.exchange"))
    except TransferError as err:
        conn.rollback()
        flash(str(err), "error")
        page, status = render_exchange(conn, user_id, 400)
        return page, status
