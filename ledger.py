"""Moving money: double-entry ledger inside one MySQL transaction.

Every successful transfer does all of these steps, or none of them:
  1. lock both account rows (SELECT ... FOR UPDATE)
  2. check status and balance
  3. insert a row in transactions
  4. update both balances
  5. insert two ledger_entries: DEBIT on the sender, CREDIT on the receiver
If anything fails, rollback() undoes every step, so money is never lost
or created halfway.
"""
import secrets
from decimal import Decimal, InvalidOperation

MAX_TRANSFER = Decimal("200000.00")


class TransferError(Exception):
    """A transfer was refused for a reason we can show to the user."""


def parse_amount(text):
    """Turn form text like '250.5' into Decimal('250.50'), or raise TransferError."""
    try:
        amount = Decimal(str(text).strip())
    except (InvalidOperation, ValueError):
        raise TransferError("Enter a valid amount.")
    if not amount.is_finite():  # rejects NaN and Infinity
        raise TransferError("Enter a valid amount.")
    if amount != amount.quantize(Decimal("0.01")):
        raise TransferError("Amount can have at most 2 decimal places.")
    if amount <= 0:
        raise TransferError("Amount must be more than zero.")
    if amount > MAX_TRANSFER:
        raise TransferError(f"Amount cannot be more than {MAX_TRANSFER}.")
    return amount.quantize(Decimal("0.01"))


def new_reference():
    """16-character reference number shown on the receipt."""
    return secrets.token_hex(8).upper()


def transfer(conn, from_account_id, to_account_id, amount,
             txn_type="TRANSFER", description=None):
    """Move `amount` between two accounts. Returns the reference number.

    Raises TransferError for things like low balance. On any error the
    whole database transaction is rolled back.
    """
    if from_account_id == to_account_id:
        raise TransferError("You cannot send money to the same account.")
    if amount <= 0:
        raise TransferError("Amount must be more than zero.")

    try:
        with conn.cursor() as cur:
            # Lock both rows until commit/rollback. Locking in id order means
            # two transfers between the same accounts can't deadlock each other.
            cur.execute(
                "SELECT id, balance, status FROM accounts "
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

            # Double entry: the two rows always have the same amount
            cur.execute(
                "INSERT INTO ledger_entries (transaction_id, account_id, entry_type, "
                "amount, balance_after) VALUES (%s, %s, 'DEBIT', %s, %s), "
                "(%s, %s, 'CREDIT', %s, %s)",
                (txn_id, from_account_id, amount, sender_after,
                 txn_id, to_account_id, amount, receiver_after),
            )

            cur.execute("UPDATE transactions SET status = 'SUCCESS' WHERE id = %s", (txn_id,))

        conn.commit()
        return reference
    except Exception:
        conn.rollback()  # undo everything above
        raise


def ledger_is_balanced(conn):
    """Check: for every transaction, total DEBIT equals total CREDIT."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT transaction_id FROM ledger_entries GROUP BY transaction_id "
            "HAVING SUM(CASE WHEN entry_type = 'DEBIT' THEN amount ELSE 0 END) "
            "    <> SUM(CASE WHEN entry_type = 'CREDIT' THEN amount ELSE 0 END)"
        )
        return cur.fetchone() is None
