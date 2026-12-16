"""Fill an empty database with FAKE demo data for local testing.

Run after loading schema.sql:   python seed.py
All names, phone numbers and PAN numbers below are made up.
"""
import sys
from decimal import Decimal

import pymysql
from werkzeug.security import generate_password_hash

from config import Config
from ledger import transfer

# Demo logins (lab only - never reuse these anywhere real)
DEMO_USERS = [
    # full_name, email, phone, password, pan, kyc_status
    ("Priya Sharma", "priya@demo.local", "9000000001", "Priya@1234", "AAAPS1111A", "VERIFIED"),
    ("Rahul Verma", "rahul@demo.local", "9000000002", "Rahul@1234", "AAAPV2222B", "VERIFIED"),
    ("Ananya Iyer", "ananya@demo.local", "9000000003", "Ananya@1234", None, "PENDING"),
]
OPENING_BALANCE = Decimal("25000.00")
BANK_CAPITAL = Decimal("10000000.00")


def connect():
    return pymysql.connect(
        host=Config.DB_HOST, port=Config.DB_PORT, user=Config.DB_USER,
        password=Config.DB_PASSWORD, database=Config.DB_NAME,
        cursorclass=pymysql.cursors.DictCursor, autocommit=False,
    )


def add_user(cur, full_name, email, phone, password, pan, kyc, role="customer"):
    cur.execute(
        "INSERT INTO users (full_name, email, phone, password_hash, role, pan_number, kyc_status) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (full_name, email, phone, generate_password_hash(password), role, pan, kyc),
    )
    return cur.lastrowid


def add_account(cur, user_id, number, upi_id, account_type="SAVINGS", balance=Decimal("0")):
    cur.execute(
        "INSERT INTO accounts (user_id, account_number, account_type, upi_id, balance) "
        "VALUES (%s, %s, %s, %s, %s)",
        (user_id, number, account_type, upi_id, balance),
    )
    return cur.lastrowid


def main():
    conn = connect()
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) AS n FROM users")
        if cur.fetchone()["n"] > 0:
            print("Database already has users. Load schema.sql again to start fresh.")
            sys.exit(1)

        # The bank's own reserve account. Its starting balance is set directly
        # (the bank's capital); every other rupee moves through the ledger.
        admin_id = add_user(cur, "Mini Bank Reserve", "admin@demo.local", "9000000000",
                            "Admin@1234", None, "VERIFIED", role="admin")
        reserve_id = add_account(cur, admin_id, "500000000001", "reserve@minibank",
                                 "CURRENT", BANK_CAPITAL)

        customer_accounts = []
        for i, (name, email, phone, password, pan, kyc) in enumerate(DEMO_USERS, start=1):
            user_id = add_user(cur, name, email, phone, password, pan, kyc)
            number = f"5000000001{i:02d}"
            upi_id = email.split("@")[0] + "@minibank"
            customer_accounts.append(add_account(cur, user_id, number, upi_id))
    conn.commit()

    # Opening deposits come from the reserve, so the ledger shows where the money came from
    for account_id in customer_accounts:
        transfer(conn, reserve_id, account_id, OPENING_BALANCE, "DEPOSIT", "Opening deposit")

    # A few transfers between customers so the dashboard has history
    priya, rahul, ananya = customer_accounts
    transfer(conn, priya, rahul, Decimal("1500.00"), description="Dinner split")
    transfer(conn, rahul, ananya, Decimal("750.50"), description="Book money")
    transfer(conn, ananya, priya, Decimal("200.00"), description="Coffee")

    conn.close()
    print("Seeded demo data. Demo logins:")
    print("  admin@demo.local / Admin@1234")
    for name, email, _, password, _, _ in DEMO_USERS:
        print(f"  {email} / {password}")


if __name__ == "__main__":
    main()
