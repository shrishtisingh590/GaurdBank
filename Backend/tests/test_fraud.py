"""Tests for the admin login and the fraud analysis system.

Uses the same seeded database as test_app.py. Each test makes its own fresh
customers, so the results don't depend on the order the tests run in.
"""
from decimal import Decimal

import pytest

import fraud
import ledger
from app import app
from db import connect
from test_app import account_id, csrf, login, q, register

RESERVE = "500000000001"


@pytest.fixture
def client():
    return app.test_client()


def admin_client():
    cl = app.test_client()
    cl.post("/admin/login", data=dict(csrf_token=csrf(cl, "/admin/login"),
                                      email="admin@demo.local", password="Admin@1234"))
    return cl


def funded_customer(amount="100000"):
    # a new customer with money in their account, plus their account id
    cl = app.test_client()
    email, _ = register(cl)
    conn = connect()
    reserve = q("SELECT id FROM accounts WHERE account_number = %s", (RESERVE,))[0]["id"]
    ledger.transfer(conn, reserve, account_id(email), Decimal(amount), "DEPOSIT", "test top-up")
    conn.close()
    return email, account_id(email)


def flagged_payment(amount="4000"):
    # a large first payment to a brand-new payee, which the new payee rule flags
    _, sender = funded_customer()
    _, receiver = funded_customer("10")
    conn = connect()
    ref, status = ledger.transfer(conn, sender, receiver, Decimal(amount))
    conn.close()
    txn = q("SELECT * FROM transactions WHERE reference = %s", (ref,))[0]
    assert status == "FLAGGED"
    return txn


def balance(acc_id):
    return q("SELECT balance FROM accounts WHERE id = %s", (acc_id,))[0]["balance"]


def admin_post(cl, url, **data):
    return cl.post(url, data=dict(csrf_token=csrf(cl, "/admin/"), **data), follow_redirects=True)


# --- separate admin login ---

def test_admin_logs_in_on_admin_page():
    cl = admin_client()
    resp = cl.get("/admin/")
    assert resp.status_code == 200
    assert "Fraud dashboard" in resp.get_data(as_text=True)


def test_admin_is_refused_on_customer_login(client):
    resp = client.post("/login", data=dict(csrf_token=csrf(client, "/login"),
                                           email="admin@demo.local", password="Admin@1234"))
    assert resp.status_code == 403
    assert client.get("/admin/").status_code in (301, 302)  # no session was made


def test_customer_is_refused_on_admin_login(client):
    resp = client.post("/admin/login", data=dict(csrf_token=csrf(client, "/admin/login"),
                                                 email="priya@demo.local", password="Priya@1234"))
    assert resp.status_code == 401
    assert "Invalid email or password" in resp.get_data(as_text=True)


def test_logged_in_customer_cannot_open_admin_pages(client):
    login(client, "priya@demo.local", "Priya@1234")
    for url in ("/admin/", "/admin/kyc", "/admin/audit"):
        assert client.get(url).status_code == 403
    token = csrf(client, "/dashboard")
    resp = client.post("/admin/accounts/freeze",
                       data=dict(csrf_token=token, account_number="500000000102", note="nope"))
    assert resp.status_code == 403
    assert q("SELECT status FROM accounts WHERE account_number = '500000000102'")[0]["status"] == "ACTIVE"


def test_logged_out_admin_page_goes_to_admin_login(client):
    resp = client.get("/admin/")
    assert resp.status_code == 302 and resp.location.endswith("/admin/login")


def test_admin_is_kept_out_of_customer_pages():
    cl = admin_client()
    resp = cl.get("/dashboard")
    assert resp.status_code == 302 and resp.location.endswith("/admin/")


def test_admin_session_times_out():
    cl = admin_client()
    with cl.session_transaction() as sess:
        sess["admin_seen"] = 0  # last seen long ago
    resp = cl.get("/admin/")
    assert resp.status_code == 302 and resp.location.endswith("/admin/login")


# --- risk score and rules ---

def test_risk_score_adds_rule_points_and_caps_at_100():
    assert fraud.risk_score([]) == 0
    assert fraud.risk_score(["late night"]) == 15
    assert fraud.risk_score(["large amount", "late night"]) == 55
    assert fraud.risk_score(list(fraud.RULE_POINTS)) == 100
    assert fraud.risk_level(10) == "low"
    assert fraud.risk_level(45) == "medium"
    assert fraud.risk_level(80) == "high"


def test_one_weak_signal_alone_is_not_flagged():
    assert fraud.risk_score(["late night"]) < fraud.FLAG_SCORE
    assert fraud.risk_score(["rapid transfers"]) < fraud.FLAG_SCORE
    assert fraud.risk_score(["rapid transfers", "late night"]) >= fraud.FLAG_SCORE


def test_late_night_uses_india_time():
    assert fraud.now_in_india().utcoffset().total_seconds() == 5.5 * 3600


def test_late_night_rule_fires_between_midnight_and_5_am_india_time(monkeypatch):
    from datetime import datetime
    _, sender = funded_customer()
    conn = connect()
    with conn.cursor() as cur:
        monkeypatch.setattr(fraud, "now_in_india", lambda: datetime(2026, 12, 22, 1, 30, tzinfo=fraud.INDIA_TIME))
        assert "late night" in fraud.fraud_reasons(cur, sender, Decimal("100"))
        monkeypatch.setattr(fraud, "now_in_india", lambda: datetime(2026, 12, 22, 15, 0, tzinfo=fraud.INDIA_TIME))
        assert "late night" not in fraud.fraud_reasons(cur, sender, Decimal("100"))
    conn.close()


def test_large_first_payment_to_new_payee_is_flagged_with_score():
    txn = flagged_payment()
    assert "new payee" in txn["flag_reason"]
    assert txn["risk_score"] >= fraud.FLAG_SCORE


def test_small_payment_gets_a_low_score():
    _, sender = funded_customer()
    _, receiver = funded_customer("10")
    conn = connect()
    ref, status = ledger.transfer(conn, sender, receiver, Decimal("500"))
    conn.close()
    txn = q("SELECT status, risk_score FROM transactions WHERE reference = %s", (ref,))[0]
    assert status == "SUCCESS" and txn["status"] == "SUCCESS"
    assert txn["risk_score"] < fraud.FLAG_SCORE


def test_big_jump_over_usual_amount_is_flagged():
    _, sender = funded_customer()
    _, receiver = funded_customer("10")
    conn = connect()
    for _ in range(3):
        ledger.transfer(conn, sender, receiver, Decimal("100"))  # usual payments of 100
    ref, status = ledger.transfer(conn, sender, receiver, Decimal("5000"))
    conn.close()
    txn = q("SELECT flag_reason, risk_score FROM transactions WHERE reference = %s", (ref,))[0]
    assert status == "FLAGGED"
    assert "unusual amount" in txn["flag_reason"]


def test_wrong_pin_attempts_before_a_payment_are_flagged(client):
    email, _ = register(client, opening_deposit="20000")
    login(client, email, "Testpass@1")
    client.post("/pin", data=dict(csrf_token=csrf(client, "/pin"), password="Testpass@1",
                                  pin="4321", confirm_pin="4321"))
    sender = account_id(email)

    def send(pin):
        return client.post("/transfer", data=dict(
            csrf_token=csrf(client, "/transfer"), from_account_id=sender,
            to_account_number="500000000102", amount="500", pin=pin), follow_redirects=True)

    for _ in range(3):
        assert "Wrong PIN" in send("0000").get_data(as_text=True)
    assert "successfully" in send("4321").get_data(as_text=True)
    txn = q("SELECT status, flag_reason FROM transactions WHERE from_account_id = %s "
            "ORDER BY id DESC LIMIT 1", (sender,))[0]
    assert txn["status"] == "FLAGGED"
    assert "wrong PIN attempts" in txn["flag_reason"]


# --- admin actions and the audit log ---

def test_admin_approves_a_flagged_payment():
    txn = flagged_payment()
    cl = admin_client()
    resp = admin_post(cl, f"/admin/flagged/{txn['id']}/approve", note="Customer confirmed by phone")
    assert "Payment approved" in resp.get_data(as_text=True)
    row = q("SELECT status, reviewed_by, reviewed_at FROM transactions WHERE id = %s", (txn["id"],))[0]
    assert row["status"] == "SUCCESS" and row["reviewed_by"] and row["reviewed_at"]
    action = q("SELECT a.action, a.note, u.email FROM admin_actions a JOIN users u ON u.id = a.admin_id "
               "WHERE a.target_type = 'TRANSACTION' AND a.target_id = %s", (txn["id"],))
    assert action[0]["action"] == "APPROVE_TXN"
    assert action[0]["email"] == "admin@demo.local"
    assert action[0]["note"] == "Customer confirmed by phone"


def test_approve_needs_a_reason():
    txn = flagged_payment()
    resp = admin_post(admin_client(), f"/admin/flagged/{txn['id']}/approve", note="")
    assert "Add a short reason" in resp.get_data(as_text=True)
    assert q("SELECT status FROM transactions WHERE id = %s", (txn["id"],))[0]["status"] == "FLAGGED"


def test_admin_reverses_a_flagged_payment():
    txn = flagged_payment()
    sender_before, receiver_before = balance(txn["from_account_id"]), balance(txn["to_account_id"])
    resp = admin_post(admin_client(), f"/admin/flagged/{txn['id']}/reverse", note="Reported as a scam")
    assert "Payment reversed" in resp.get_data(as_text=True)
    assert balance(txn["from_account_id"]) == sender_before + txn["amount"]
    assert balance(txn["to_account_id"]) == receiver_before - txn["amount"]
    assert q("SELECT status FROM transactions WHERE id = %s", (txn["id"],))[0]["status"] == "REVERSED"
    refund = q("SELECT * FROM transactions WHERE txn_type = 'REVERSAL' AND description = %s",
               (f"Reversal of {txn['reference']}",))
    assert len(refund) == 1
    assert refund[0]["from_account_id"] == txn["to_account_id"]
    entries = q("SELECT entry_type FROM ledger_entries WHERE transaction_id = %s", (refund[0]["id"],))
    assert sorted(e["entry_type"] for e in entries) == ["CREDIT", "DEBIT"]
    assert q("SELECT action FROM admin_actions WHERE target_id = %s AND target_type = 'TRANSACTION'",
             (txn["id"],))[0]["action"] == "REVERSE_TXN"


def test_reversal_is_refused_when_receiver_spent_the_money():
    txn = flagged_payment()
    # the receiver moves the money on before the bank reviews it
    conn = connect()
    reserve = q("SELECT id FROM accounts WHERE account_number = %s", (RESERVE,))[0]["id"]
    ledger.transfer(conn, txn["to_account_id"], reserve, balance(txn["to_account_id"]), "EMI", "spent")
    conn.close()
    resp = admin_post(admin_client(), f"/admin/flagged/{txn['id']}/reverse", note="Scam")
    assert "no longer has enough money" in resp.get_data(as_text=True)
    assert q("SELECT status FROM transactions WHERE id = %s", (txn["id"],))[0]["status"] == "FLAGGED"


def test_reviewed_payment_cannot_be_reviewed_twice():
    txn = flagged_payment()
    cl = admin_client()
    admin_post(cl, f"/admin/flagged/{txn['id']}/reverse", note="Scam")
    before = balance(txn["from_account_id"])
    resp = admin_post(cl, f"/admin/flagged/{txn['id']}/reverse", note="Scam again")
    assert "not waiting for review" in resp.get_data(as_text=True)
    assert balance(txn["from_account_id"]) == before


def test_freeze_blocks_payments_and_unfreeze_restores_them():
    email, acc = funded_customer()
    _, other = funded_customer("10")
    number = q("SELECT account_number FROM accounts WHERE id = %s", (acc,))[0]["account_number"]
    cl = admin_client()
    resp = admin_post(cl, "/admin/accounts/freeze", account_number=number, note="Many flagged payments")
    assert "is now frozen" in resp.get_data(as_text=True)

    conn = connect()
    with pytest.raises(ledger.TransferError) as err:
        ledger.transfer(conn, acc, other, Decimal("100"))
    assert "frozen" in str(err.value)
    with pytest.raises(ledger.TransferError):
        ledger.transfer(conn, other, acc, Decimal("5"))  # can't receive either

    admin_post(cl, "/admin/accounts/unfreeze", account_number=number, note="Checked with customer")
    ref, _ = ledger.transfer(conn, acc, other, Decimal("100"))
    conn.close()
    assert ref
    actions = [r["action"] for r in q("SELECT action FROM admin_actions WHERE target_type = 'ACCOUNT' "
                                      "AND target_id = %s ORDER BY id", (acc,))]
    assert actions == ["FREEZE_ACCOUNT", "UNFREEZE_ACCOUNT"]


def test_flagged_payment_can_be_reversed_after_freezing_receiver():
    txn = flagged_payment()
    number = q("SELECT account_number FROM accounts WHERE id = %s",
               (txn["to_account_id"],))[0]["account_number"]
    cl = admin_client()
    admin_post(cl, "/admin/accounts/freeze", account_number=number, note="Suspected mule account")
    resp = admin_post(cl, f"/admin/flagged/{txn['id']}/reverse", note="Scam")
    assert "Payment reversed" in resp.get_data(as_text=True)


def test_reserve_account_cannot_be_frozen():
    resp = admin_post(admin_client(), "/admin/accounts/freeze", account_number=RESERVE, note="test")
    assert "cannot be frozen" in resp.get_data(as_text=True)
    assert q("SELECT status FROM accounts WHERE account_number = %s", (RESERVE,))[0]["status"] == "ACTIVE"


def test_admin_login_and_actions_show_in_audit_log():
    txn = flagged_payment()
    cl = admin_client()
    admin_post(cl, f"/admin/flagged/{txn['id']}/approve", note="Looks fine")
    page = cl.get("/admin/audit").get_data(as_text=True)
    assert "APPROVE_TXN" in page and "LOGIN" in page and "Looks fine" in page


def test_dashboard_shows_rules_and_riskiest_accounts():
    flagged_payment()
    page = admin_client().get("/admin/").get_data(as_text=True)
    for text in ("Review queue", "Rules triggered", "Riskiest accounts", "new payee"):
        assert text in page


def test_money_is_still_conserved():
    total = q("SELECT COALESCE(SUM(balance), 0) AS s FROM accounts")[0]["s"]
    assert total == Decimal("10000000.00")
