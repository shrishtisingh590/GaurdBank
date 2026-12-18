"""End-to-end tests for Mini Bank, run by GitHub Actions on every push.

The workflow loads database/schema.sql and runs database/seed.py into a MySQL
service first, so the demo users (priya/rahul/ananya) and the bank reserve
already exist. Database settings come from the same environment variables the
app reads (DB_HOST, DB_PORT, DB_USER, DB_PASSWORD, DB_NAME).
"""
import os
import re
import uuid
from decimal import Decimal

import pymysql
import pytest

from app import app
import ledger
from db import connect


def db():
    return pymysql.connect(
        host=os.getenv("DB_HOST", "127.0.0.1"),
        port=int(os.getenv("DB_PORT", "3306")),
        user=os.getenv("DB_USER", "minibank_user"),
        password=os.getenv("DB_PASSWORD", ""),
        database=os.getenv("DB_NAME", "minibank"),
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=True,
    )


def q(sql, args=()):
    conn = db()
    with conn.cursor() as cur:
        cur.execute(sql, args)
        rows = cur.fetchall()
    conn.close()
    return rows


def account_id(email):
    return q("SELECT a.id FROM users u JOIN accounts a ON a.user_id = u.id "
             "WHERE u.email = %s", (email,))[0]["id"]


@pytest.fixture
def client():
    return app.test_client()


def csrf(cl, url):
    page = cl.get(url).get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)


def login(cl, email, password):
    cl.post("/login", data=dict(csrf_token=csrf(cl, "/login"),
                                email=email, password=password))


def register(cl, opening_deposit=""):
    suffix = uuid.uuid4().hex[:8]
    email = f"ci_{suffix}@test.local"
    phone = "9" + uuid.uuid4().int.__str__()[:9]
    data = dict(csrf_token=csrf(cl, "/register"), full_name="CI User",
                email=email, phone=phone, password="Testpass@1",
                confirm_password="Testpass@1", opening_deposit=opening_deposit)
    resp = cl.post("/register", data=data, follow_redirects=True)
    return email, resp


def test_login_page_loads(client):
    assert client.get("/login").status_code == 200


def test_logged_out_is_redirected(client):
    assert client.get("/dashboard").status_code in (301, 302)


def test_register_then_login(client):
    email, resp = register(client)
    assert resp.status_code == 200
    login(client, email, "Testpass@1")
    assert client.get("/dashboard").status_code == 200


def test_opening_deposit_credits_the_account(client):
    email, _ = register(client, opening_deposit="2500")
    balance = q("SELECT a.balance FROM users u JOIN accounts a ON a.user_id = u.id "
                "WHERE u.email = %s", (email,))[0]["balance"]
    assert balance == Decimal("2500.00")


def test_opening_deposit_over_cap_is_refused(client):
    email, resp = register(client, opening_deposit="60000")
    assert "at most" in resp.get_data(as_text=True).lower()
    assert q("SELECT id FROM users WHERE email = %s", (email,)) == ()


def test_transfer_moves_money(client):
    login(client, "priya@demo.local", "Priya@1234")
    before = q("SELECT balance FROM accounts WHERE id = %s", (account_id("priya@demo.local"),))[0]["balance"]
    resp = client.post("/transfer", data=dict(
        csrf_token=csrf(client, "/transfer"),
        from_account_id=account_id("priya@demo.local"),
        to_account_number="500000000102", amount="100", pin="1234"),
        follow_redirects=True)
    assert "successfully" in resp.get_data(as_text=True)
    after = q("SELECT balance FROM accounts WHERE id = %s", (account_id("priya@demo.local"),))[0]["balance"]
    assert after == before - Decimal("100.00")


def test_split_by_upi_and_account_number(client):
    login(client, "priya@demo.local", "Priya@1234")
    resp = client.post("/split", data=dict(
        csrf_token=csrf(client, "/split"), description="CI dinner", amount="900",
        receive_account_id=account_id("priya@demo.local"),
        participants="rahul@minibank, 500000000103"), follow_redirects=True)
    assert "owes you 300.00" in resp.get_data(as_text=True)


def test_scam_shield_blocks_big_first_payment():
    conn = connect()
    reserve = account_id_via(conn, "500000000001")
    # two fresh accounts so the test does not depend on seeded payment history
    cl = app.test_client()
    sender_email, _ = register(cl)
    receiver_email, _ = register(cl)
    sender = account_id(sender_email)
    receiver = account_id(receiver_email)
    ledger.transfer(conn, reserve, sender, Decimal("100000"), "DEPOSIT", "ci top-up")
    with pytest.raises(ledger.TransferError) as err:
        ledger.transfer(conn, sender, receiver, Decimal("6000"))
    assert "new payee" in str(err.value)
    # under the first-payment limit it goes through
    ref, status = ledger.transfer(conn, sender, receiver, Decimal("4000"))
    assert ref and status in ("SUCCESS", "FLAGGED")


def account_id_via(conn, number):
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM accounts WHERE account_number = %s", (number,))
        return cur.fetchone()["id"]


def test_statement_pdf_downloads(client):
    login(client, "priya@demo.local", "Priya@1234")
    resp = client.get("/statement?format=pdf")
    assert resp.status_code == 200
    assert resp.mimetype == "application/pdf"
    assert resp.get_data()[:4] == b"%PDF"


def test_money_is_conserved():
    total = q("SELECT COALESCE(SUM(balance), 0) AS s FROM accounts")[0]["s"]
    assert total == Decimal("10000000.00")
