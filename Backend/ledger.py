import secrets
from decimal import Decimal, InvalidOperation

from fraud import (
    FLAG_SCORE,
    NEW_PAYEE_COOLING_HOURS,
    NEW_PAYEE_FIRST_LIMIT,
    fraud_reasons,
    is_protected_payee,
    risk_score,
)

MAX_TRANSFER = Decimal("200000.00")


class TransferError(Exception):
    pass


def parse_amount(text):
    try:
        amount = Decimal(str(text).strip())
    except (InvalidOperation, ValueError):
        raise TransferError("Enter a valid amount.")
    if not amount.is_finite():  # NaN, Infinity
        raise TransferError("Enter a valid amount.")
    if amount != amount.quantize(Decimal("0.01")):
        raise TransferError("Amount can have at most 2 decimal places.")
    if amount <= 0:
        raise TransferError("Amount must be more than zero.")
    if amount > MAX_TRANSFER:
        raise TransferError(f"Amount cannot be more than {MAX_TRANSFER}.")
    return amount.quantize(Decimal("0.01"))


def new_reference():
    return secrets.token_hex(8).upper()


def apply_transfer(cur, from_account_id, to_account_id, amount,
                   txn_type="TRANSFER", description=None):
    # moves money and writes a DEBIT + CREDIT entry on an open cursor.
    # the caller runs this inside a transaction and commits. returns (reference, status).
    if from_account_id == to_account_id:
        raise TransferError("You cannot send money to the same account.")
    if amount <= 0:
        raise TransferError("Amount must be more than zero.")

    # lock both rows (in id order) until commit/rollback
    cur.execute(
        "SELECT id, balance, daily_limit, status FROM accounts "
        "WHERE id IN (%s, %s) ORDER BY id FOR UPDATE",
        (from_account_id, to_account_id),
    )
    rows = {row["id"]: row for row in cur.fetchall()}
    sender = rows.get(from_account_id)
    receiver = rows.get(to_account_id)

    if sender is None or receiver is None:
        raise TransferError("Account not found.")
    # a reversal (admin sending a flagged payment back) still works on a frozen account,
    # so the bank can freeze a suspect account first and then pull the money back
    allowed = ("ACTIVE", "FROZEN") if txn_type == "REVERSAL" else ("ACTIVE",)
    if sender["status"] not in allowed or receiver["status"] not in allowed:
        if "FROZEN" in (sender["status"], receiver["status"]):
            raise TransferError("One of the accounts is frozen by the bank.")
        raise TransferError("One of the accounts is not active.")
    if sender["balance"] < amount:
        raise TransferError("Insufficient balance.")

    reasons, score = [], None
    if txn_type in ("TRANSFER", "UPI"):
        # daily limit: total sent today + this amount
        cur.execute(
            "SELECT COALESCE(SUM(amount), 0) AS sent FROM transactions "
            "WHERE from_account_id = %s AND txn_type IN ('TRANSFER', 'UPI') "
            "AND status IN ('SUCCESS', 'FLAGGED') AND created_at >= CURDATE()",
            (from_account_id,),
        )
        sent_today = cur.fetchone()["sent"]
        if sent_today + amount > sender["daily_limit"]:
            left = sender["daily_limit"] - sent_today
            raise TransferError(f"Daily limit reached. You can send {left} more today.")

        # scam shield: new payees are capped for the first day
        protected = is_protected_payee(cur, from_account_id, to_account_id)
        if protected and amount > NEW_PAYEE_FIRST_LIMIT:
            raise TransferError(
                f"This is a new payee, so the first transfers are limited to "
                f"{NEW_PAYEE_FIRST_LIMIT} for {NEW_PAYEE_COOLING_HOURS} hours. "
                f"Send a smaller amount, or try again later once the payee is trusted."
            )
        reasons = fraud_reasons(cur, from_account_id, amount, new_payee=protected)
        score = risk_score(reasons)

    sender_after = sender["balance"] - amount
    receiver_after = receiver["balance"] + amount
    reference = new_reference()

    cur.execute(
        "INSERT INTO transactions (reference, txn_type, from_account_id, "
        "to_account_id, amount, status, description) "
        "VALUES (%s, %s, %s, %s, %s, 'PENDING', %s)",
        (reference, txn_type, from_account_id, to_account_id, amount, description),
    )
    txn_id = cur.lastrowid

    cur.execute("UPDATE accounts SET balance = %s WHERE id = %s",
                (sender_after, from_account_id))
    cur.execute("UPDATE accounts SET balance = %s WHERE id = %s",
                (receiver_after, to_account_id))

    cur.execute(
        "INSERT INTO ledger_entries (transaction_id, account_id, entry_type, "
        "amount, balance_after) VALUES (%s, %s, 'DEBIT', %s, %s), "
        "(%s, %s, 'CREDIT', %s, %s)",
        (txn_id, from_account_id, amount, sender_after,
         txn_id, to_account_id, amount, receiver_after),
    )

    status = "FLAGGED" if score is not None and score >= FLAG_SCORE else "SUCCESS"
    cur.execute("UPDATE transactions SET status = %s, flag_reason = %s, risk_score = %s "
                "WHERE id = %s",
                (status, ", ".join(reasons) or None, score, txn_id))
    return reference, status


def transfer(conn, from_account_id, to_account_id, amount,
             txn_type="TRANSFER", description=None):
    # moves money in its own transaction and rolls back on any error.
    # returns (reference, status) where status is SUCCESS or FLAGGED.
    try:
        with conn.cursor() as cur:
            result = apply_transfer(cur, from_account_id, to_account_id, amount,
                                    txn_type, description)
        conn.commit()
        return result
    except Exception:
        conn.rollback()
        raise
