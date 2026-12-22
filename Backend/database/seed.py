# Adds fake demo data. Run after loading schema.sql:  python Backend/database/seed.py
import os
import sys
from datetime import date, timedelta
from decimal import Decimal

# the app modules (db.py, ledger.py etc.) live in the Backend folder above
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from werkzeug.security import generate_password_hash

import finance
from db import connect
from ledger import transfer
from products import add_months

# demo logins (all fake)
DEMO_USERS = [
    # full_name, email, phone, password, pan, kyc_status
    ("Priya Sharma", "priya@demo.local", "9000000001", "Priya@1234", "AAAPS1111A", "VERIFIED"),
    ("Rahul Verma", "rahul@demo.local", "9000000002", "Rahul@1234", "AAAPV2222B", "VERIFIED"),
    ("Ananya Iyer", "ananya@demo.local", "9000000003", "Ananya@1234", None, "PENDING"),
]
DEMO_PIN = "1234"
# set ADMIN_PASSWORD in .env when seeding a hosted copy, so the admin password isn't public
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "Admin@1234")
OPENING_BALANCE = Decimal("25000.00")
BANK_CAPITAL = Decimal("10000000.00")


def add_user(cur, full_name, email, phone, password, pan, kyc, role="customer"):
    cur.execute(
        "INSERT INTO users (full_name, email, phone, password_hash, txn_pin_hash, role, "
        "pan_number, kyc_status) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
        (full_name, email, phone, generate_password_hash(password),
         generate_password_hash(DEMO_PIN), role, pan, kyc),
    )
    return cur.lastrowid


# sample reference rates: INR per 1 unit of each currency (not a live market feed)
FX_RATES = [
    ("USD", "United States dollar", Decimal("83.5000")),
    ("EUR", "Euro", Decimal("90.2000")),
    ("GBP", "British pound", Decimal("105.7500")),
    ("AED", "UAE dirham", Decimal("22.7500")),
    ("SGD", "Singapore dollar", Decimal("62.3000")),
    ("AUD", "Australian dollar", Decimal("55.1000")),
    ("CAD", "Canadian dollar", Decimal("61.4000")),
    ("JPY", "Japanese yen", Decimal("0.5600")),
]


def seed_fx_rates(cur):
    for code, name, rate in FX_RATES:
        cur.execute(
            "INSERT INTO fx_rates (code, name, rate_inr, margin_percent) VALUES (%s, %s, %s, 1.00)",
            (code, name, rate),
        )


def add_account(cur, user_id, number, upi_id, account_type="SAVINGS", balance=Decimal("0")):
    cur.execute(
        "INSERT INTO accounts (user_id, account_number, account_type, upi_id, balance) "
        "VALUES (%s, %s, %s, %s, %s)",
        (user_id, number, account_type, upi_id, balance),
    )
    return cur.lastrowid


def open_demo_fd(conn, reserve_id, user_id, account_id):
    # a deposit opened over a year ago, so it has already matured and can be claimed
    principal, rate, tenure = Decimal("10000.00"), Decimal("6.50"), 12
    maturity = finance.maturity_amount(principal, rate, tenure, "COMPOUND")
    opened = date.today() - timedelta(days=400)
    transfer(conn, account_id, reserve_id, principal, "FD_OPEN", "Fixed deposit opened")
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO fixed_deposits (user_id, account_id, principal, interest_rate, "
            "interest_type, tenure_months, maturity_amount, opened_on, maturity_date) "
            "VALUES (%s, %s, %s, %s, 'COMPOUND', %s, %s, %s, %s)",
            (user_id, account_id, principal, rate, tenure, maturity,
             opened, add_months(opened, tenure)),
        )
    conn.commit()


def open_demo_loan(conn, reserve_id, user_id, account_id):
    principal, rate, tenure = Decimal("50000.00"), Decimal("11.50"), 12
    emi = finance.emi(principal, rate, tenure)
    opened = date.today()
    transfer(conn, reserve_id, account_id, principal, "LOAN", "Loan disbursed")
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO loans (user_id, account_id, principal, interest_rate, tenure_months, "
            "emi_amount, outstanding, opened_on) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (user_id, account_id, principal, rate, tenure, emi, principal, opened),
        )
        loan_id = cur.lastrowid
        for emi_no, amount, principal_part, interest_part, _ in finance.emi_schedule(principal, rate, tenure):
            cur.execute(
                "INSERT INTO loan_emis (loan_id, emi_no, due_date, amount, principal_part, "
                "interest_part) VALUES (%s, %s, %s, %s, %s, %s)",
                (loan_id, emi_no, add_months(opened, emi_no), amount, principal_part, interest_part),
            )
    conn.commit()


def main():
    conn = connect()
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) AS n FROM users")
        if cur.fetchone()["n"] > 0:
            print("Database already has users. Load schema.sql again to start fresh.")
            sys.exit(1)

        # bank reserve account, opening deposits come from here
        admin_id = add_user(cur, "GuardBank Reserve", "admin@demo.local", "9000000000",
                            ADMIN_PASSWORD, None, "VERIFIED", role="admin")
        reserve_id = add_account(cur, admin_id, "500000000001", "reserve@guardbank",
                                 "CURRENT", BANK_CAPITAL)
        seed_fx_rates(cur)

        customers = []
        for i, (name, email, phone, password, pan, kyc) in enumerate(DEMO_USERS, start=1):
            user_id = add_user(cur, name, email, phone, password, pan, kyc)
            number = f"5000000001{i:02d}"
            upi_id = email.split("@")[0] + "@guardbank"
            customers.append((user_id, add_account(cur, user_id, number, upi_id)))
    conn.commit()

    for _, account_id in customers:
        transfer(conn, reserve_id, account_id, OPENING_BALANCE, "DEPOSIT", "Opening deposit")

    # some history
    (priya_id, priya), (rahul_id, rahul), (ananya_id, ananya) = customers
    transfer(conn, priya, rahul, Decimal("1500.00"), description="Dinner split")
    transfer(conn, rahul, ananya, Decimal("750.50"), description="Book money")
    transfer(conn, ananya, priya, Decimal("200.00"), description="Coffee")
    # a large first payment to a new payee, so the fraud dashboard has something to review
    transfer(conn, ananya, rahul, Decimal("4500.00"), description="Concert tickets")

    # a matured deposit to claim, and a loan to pay EMIs on
    open_demo_fd(conn, reserve_id, priya_id, priya)
    open_demo_loan(conn, reserve_id, rahul_id, rahul)

    conn.close()
    print("Seeded demo data. Demo logins:")
    print("  admin@demo.local / (ADMIN_PASSWORD, default Admin@1234)")
    for name, email, _, password, _, _ in DEMO_USERS:
        print(f"  {email} / {password}")
    print(f"Transaction PIN for all demo users: {DEMO_PIN}")


if __name__ == "__main__":
    main()
