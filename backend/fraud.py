from datetime import datetime
from decimal import Decimal

LARGE_AMOUNT = Decimal("50000.00")
RAPID_COUNT = 3       # 3 or more transfers...
RAPID_MINUTES = 5     # ...in the last 5 minutes
NIGHT_HOURS = range(0, 5)  # 12 am to 5 am

# Scam shield: the first payments to a brand-new payee are limited, so a scam
# cannot drain the account with one big transfer before the owner notices.
NEW_PAYEE_FIRST_LIMIT = Decimal("5000.00")  # most you can send a new payee at first
NEW_PAYEE_COOLING_HOURS = 24                # how long the lower limit stays on
NEW_PAYEE_WARN = Decimal("2000.00")         # flag (not block) new-payee transfers from here


def is_protected_payee(cur, from_account_id, to_account_id):
    # True while this payee is new or still inside the cooling-off window.
    cur.execute(
        "SELECT MIN(created_at) AS first_paid, NOW() AS now_ts FROM transactions "
        "WHERE from_account_id = %s AND to_account_id = %s "
        "AND txn_type IN ('TRANSFER', 'UPI') AND status IN ('SUCCESS', 'FLAGGED')",
        (from_account_id, to_account_id),
    )
    row = cur.fetchone()
    first_paid, now_ts = row["first_paid"], row["now_ts"]
    if first_paid is None:
        return True  # never paid before
    hours_since = (now_ts - first_paid).total_seconds() / 3600
    return hours_since < NEW_PAYEE_COOLING_HOURS


def fraud_reasons(cur, account_id, amount):
    # returns a list of rules this transfer matches (empty list = looks normal)
    reasons = []
    if amount >= LARGE_AMOUNT:
        reasons.append("large amount")

    cur.execute(
        "SELECT COUNT(*) AS n FROM transactions WHERE from_account_id = %s "
        "AND status IN ('SUCCESS', 'FLAGGED') "
        "AND created_at >= NOW() - INTERVAL %s MINUTE",
        (account_id, RAPID_MINUTES),
    )
    if cur.fetchone()["n"] >= RAPID_COUNT:
        reasons.append("rapid transfers")

    if datetime.now().hour in NIGHT_HOURS:
        reasons.append("late night")
    return reasons
