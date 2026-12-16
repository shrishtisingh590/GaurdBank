import secrets
from decimal import Decimal, InvalidOperation

from fraud import fraud_reasons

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


def transfer(conn, from_account_id, to_account_id, amount,
             txn_type="TRANSFER", description=None):
    # moves money and writes a DEBIT + CREDIT entry. everything is rolled back on error.
    # returns (reference, status) where status is SUCCESS or FLAGGED
    if from_account_id == to_account_id:
        raise TransferError("You cannot send money to the same account.")
    if amount <= 0:
        raise TransferError("Amount must be more than zero.")

    try:
        with conn.cursor() as cur:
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
            if sender["status"] != "ACTIVE" or receiver["status"] != "ACTIVE":
                raise TransferError("One of the accounts is not active.")
            if sender["balance"] < amount:
                raise TransferError("Insufficient balance.")

            reasons = []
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
                reasons = fraud_reasons(cur, from_account_id, amount)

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

            status = "FLAGGED" if reasons else "SUCCESS"
            cur.execute("UPDATE transactions SET status = %s, flag_reason = %s WHERE id = %s",
                        (status, ", ".join(reasons) or None, txn_id))

        conn.commit()
        return reference, status
    except Exception:
        conn.rollback()
        raise

