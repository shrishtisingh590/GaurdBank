# mini-bank
A small banking web app in Flask and MySQL with user accounts, a double-entry ledger and safe transfers. Built as a local lab for practising web app security testing.

It runs on 127.0.0.1 only, so don't deploy it anywhere public.

## Features

- Register / login / logout (hashed passwords, sessions)
- Accounts with account number and UPI ID
- Send money between accounts
- Double-entry ledger (every transfer has a debit and a credit entry)
- Transfers run in a MySQL transaction and roll back on any error
- CSRF tokens on forms
- Audit log for logins and transfers

## Tech

Python, Flask, MySQL (PyMySQL), HTML, CSS

## Setup

Needs Python 3.10+ and MySQL 8.

1. Clone and create a virtual environment

```
git clone https://github.com/shrishtisingh590/mini-bank.git
cd mini-bank
python -m venv .venv
```

Activate it: `.venv\Scripts\activate` on Windows, `source .venv/bin/activate` on Linux. Then:

```
pip install -r requirements.txt
```

2. Create the database. Open MySQL from the project folder with `mysql -u root -p` and run:

```sql
SOURCE schema.sql;
CREATE USER 'minibank_user'@'localhost' IDENTIFIED BY 'your-password';
GRANT SELECT, INSERT, UPDATE, DELETE ON minibank.* TO 'minibank_user'@'localhost';
FLUSH PRIVILEGES;
```

3. Copy `.env.example` to `.env` and set `SECRET_KEY` and `DB_PASSWORD`. You can make a secret key with:

```
python -c "import secrets; print(secrets.token_hex(32))"
```

4. Add demo data (optional)

```
python seed.py
```

Demo users: `priya@demo.local` / `Priya@1234`, `rahul@demo.local` / `Rahul@1234`, `ananya@demo.local` / `Ananya@1234`

5. Run

```
python app.py
```

Then open http://127.0.0.1:5000

To reset the data, run `SOURCE schema.sql;` again and then `python seed.py`.

## Troubleshooting

- `Access denied for user 'minibank_user'@'127.0.0.1'`: set `DB_HOST=localhost` in `.env`, or create the user for `'127.0.0.1'` as well.
- `Can't connect to MySQL server`: MySQL service isn't running.

## To do

- UPI payments with daily limit and PIN
- Fraud checks
- Statements and KYC page
- Vulnerable version for testing + fixed version
