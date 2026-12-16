from datetime import datetime
from decimal import Decimal

LARGE_AMOUNT = Decimal("50000.00")
RAPID_COUNT = 3       # 3 or more transfers...
RAPID_MINUTES = 5     # ...in the last 5 minutes
NIGHT_HOURS = range(0, 5)  # 12 am to 5 am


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
