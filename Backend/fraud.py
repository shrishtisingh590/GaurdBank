from datetime import datetime, timedelta, timezone
from decimal import Decimal

# Every payment (bank transfer or UPI) gets a risk score from 0 to 100. Each rule
# that matches adds its points, and the payment is flagged for an admin when the
# total reaches FLAG_SCORE. One weak signal on its own (say, a late-night payment)
# is recorded with its score but not flagged; two together are.
RULE_POINTS = {
    "large amount": 40,
    "unusual amount": 35,        # much bigger than what this account usually sends
    "wrong PIN attempts": 30,    # several wrong PINs just before this payment
    "new payee": 30,             # a large first payment to someone never paid before
    "rapid transfers": 25,
    "late night": 15,
}
FLAG_SCORE = 30

LARGE_AMOUNT = Decimal("50000.00")
RAPID_COUNT = 3       # 3 or more transfers...
RAPID_MINUTES = 5     # ...in the last 5 minutes
NIGHT_HOURS = range(0, 5)  # 12 am to 5 am, India time
# India time is UTC+5:30 all year (no daylight saving). The rule uses it directly,
# because the live server (Render) runs on UTC and its own clock would be 5.5 hours behind.
INDIA_TIME = timezone(timedelta(hours=5, minutes=30), "IST")

# unusual amount: at least 5x the account's average payment over the last 90 days,
# once it has a few payments to compare against
JUMP_TIMES = Decimal("5")
JUMP_MIN_HISTORY = 3
JUMP_MIN_AMOUNT = Decimal("5000.00")
JUMP_DAYS = 90

# wrong PIN attempts: 3 or more wrong PINs in the 15 minutes before the payment
PIN_FAIL_COUNT = 3
PIN_FAIL_MINUTES = 15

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


def now_in_india():
    return datetime.now(INDIA_TIME)


def fraud_reasons(cur, account_id, amount, new_payee=False):
    # returns a list of rules this payment matches (empty list = looks normal)
    reasons = []
    if amount >= LARGE_AMOUNT:
        reasons.append("large amount")

    # compare with what this account usually sends
    cur.execute(
        "SELECT COUNT(*) AS n, AVG(amount) AS usual FROM transactions "
        "WHERE from_account_id = %s AND txn_type IN ('TRANSFER', 'UPI') "
        "AND status IN ('SUCCESS', 'FLAGGED') "
        "AND created_at >= NOW() - INTERVAL %s DAY",
        (account_id, JUMP_DAYS),
    )
    row = cur.fetchone()
    if (row["n"] >= JUMP_MIN_HISTORY and amount >= JUMP_MIN_AMOUNT
            and amount >= Decimal(row["usual"]) * JUMP_TIMES):
        reasons.append("unusual amount")

    cur.execute(
        "SELECT COUNT(*) AS n FROM audit_log l JOIN accounts a ON a.user_id = l.user_id "
        "WHERE a.id = %s AND l.action = 'PIN_FAILED' "
        "AND l.created_at >= NOW() - INTERVAL %s MINUTE",
        (account_id, PIN_FAIL_MINUTES),
    )
    if cur.fetchone()["n"] >= PIN_FAIL_COUNT:
        reasons.append("wrong PIN attempts")

    if new_payee and amount >= NEW_PAYEE_WARN:
        reasons.append("new payee")

    cur.execute(
        "SELECT COUNT(*) AS n FROM transactions WHERE from_account_id = %s "
        "AND status IN ('SUCCESS', 'FLAGGED') "
        "AND created_at >= NOW() - INTERVAL %s MINUTE",
        (account_id, RAPID_MINUTES),
    )
    if cur.fetchone()["n"] >= RAPID_COUNT:
        reasons.append("rapid transfers")

    if now_in_india().hour in NIGHT_HOURS:
        reasons.append("late night")
    return reasons


def risk_score(reasons):
    return min(100, sum(RULE_POINTS.get(r, 0) for r in reasons))


def risk_level(score):
    # used for the coloured label on the admin pages
    if score is None or score < FLAG_SCORE:
        return "low"
    if score < 60:
        return "medium"
    return "high"
