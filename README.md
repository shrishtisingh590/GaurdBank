# mini-bank

A small banking web app built with Flask and MySQL.

[![Tests](https://github.com/shrishtisingh590/miniBank/actions/workflows/tests.yml/badge.svg)](https://github.com/shrishtisingh590/miniBank/actions/workflows/tests.yml)

**Live demo:** https://mini-bank-ih4k.onrender.com

The demo runs on a free server, so the first page can take up to a minute to wake up. Sign in
with one of the demo accounts listed below, or register your own and choose an opening balance.

## What it is

mini-bank is a student project that models the core of a retail bank: accounts, money
transfers, UPI-style payments, fixed deposits and loans. Every rupee is tracked with a
double-entry ledger, so the books always balance. It is meant to be read and run on your
own machine, not used with real money.

## Screenshots

**Dashboard** — your accounts and recent activity at a glance.

![Dashboard](Frontend/screenshots/dashboard.png)

**Send money** — transfer by account number, confirmed with a transaction PIN.

![Send money](Frontend/screenshots/send-money.png)

**Account statement** — any date range, with CSV and PDF download.

![Account statement](Frontend/screenshots/statement.png)

**Split a bill** — enter friends' UPI IDs or account numbers and collect each share into your own UPI ID.

![Split a bill](Frontend/screenshots/split-bills.png)

**Buy currency** — buy foreign currency against your rupee balance at live rates.

![Buy currency](Frontend/screenshots/buy-currency.png)

## Features

- Register, log in and log out, with hashed passwords and sessions
- Choose an opening deposit when you register, paid in from the bank's reserve
- Accounts with an account number and a UPI ID
- Add money: a simulated deposit paid in from the bank's reserve, up to 50,000 a day
- Send money by account number, or pay by UPI ID
- 4-digit transaction PIN on every payment, locked after 5 wrong tries
- Daily transfer limit per account
- Fraud checks: large, rapid or late-night transfers are flagged for an admin
- Scam shield: the first payments to a brand-new payee are capped and flagged for a day, so a scam cannot drain an account in one go
- KYC details (PAN, date of birth, address); transfers above 10,000 need verified KYC
- Account statement for any date range, downloadable as CSV or PDF
- Fixed deposits with simple or compound interest and a maturity payout
- Loans with a full EMI schedule and EMI payments from the account
- Split bills: enter friends' UPI IDs or account numbers, split the total equally, and collect each share into your own UPI ID through the ledger
- Currency exchange: buy and sell foreign currency against your rupee balance; mid rates come from a free public feed, refreshed once a day and cached in the database, with the bank's margin on top
- Activity log of a user's own actions
- Admin page: flagged transactions, KYC approval and the audit log
- Automated tests that run on every push through GitHub Actions

## Tech stack

| Layer     | Tool                     | Purpose                                     |
|-----------|--------------------------|---------------------------------------------|
| Language  | Python 3.10+             | Application code                            |
| Framework | Flask                    | Routing, request handling, sessions         |
| Templates | Jinja2                   | Server-rendered HTML pages                  |
| Database  | MySQL 8                  | Stores users, accounts, ledger and products |
| Driver    | PyMySQL                  | Talks to MySQL from Python                  |
| Frontend  | Plain HTML and CSS       | Simple pages, no JavaScript framework        |
| Passwords | Werkzeug security        | Password and PIN hashing                     |
| PDF       | fpdf2                    | Monthly statement downloads                  |
| Testing   | pytest + GitHub Actions  | Automated tests on every push               |
| Hosting   | Render + gunicorn        | The live demo                               |

## Architecture

```
Browser (HTML forms)
      |
      v
Flask routes (blueprints: auth, bank, products, split, forex, admin)
      |
      v
Services (ledger, finance, fraud)   <- the money and interest logic
      |
      v
MySQL (PyMySQL, transactions with row locks)
```

A request comes in from a form, a blueprint handles it, the service layer does the money
maths inside a database transaction, and MySQL stores the result. The ledger writes a
DEBIT and a CREDIT row for every movement, so the accounts always add up.

## Project structure

```
mini-bank/
  Backend/              # all the Python
    app.py              # creates the Flask app, security headers, CSRF
    config.py           # reads settings from .env
    db.py               # one MySQL connection per request
    helpers.py          # login check, CSRF, audit log
    auth.py             # register, login, logout          (routes)
    bank.py             # dashboard, transfer, UPI, PIN, KYC, statement, activity (routes)
    products.py         # deposits, loans and add money     (routes)
    split.py            # split a bill between users         (routes)
    forex.py            # buy and sell foreign currency      (routes)
    admin.py            # admin review pages                (routes)
    ledger.py           # double-entry money transfer        (service)
    finance.py          # interest and EMI maths             (service)
    fraud.py            # fraud rules                        (service)
    database/           # the database
      schema.sql        # creates the database and tables
      upgrade.sql       # adds newer tables to a database already set up
      init_db.py        # loads schema.sql on a hosted database
      seed.py           # loads demo users and data
    tests/              # automated tests
      test_app.py       # end-to-end tests run on every push
    requirements.txt    # Python packages
    requirements-dev.txt  # the above plus pytest, for running the tests
    .env.example        # sample settings to copy to .env

  Frontend/             # everything the browser sees
    templates/          # Jinja2 HTML pages
    static/style.css    # white-and-blue styling
    screenshots/        # images used in this README

  .github/workflows/
    tests.yml           # GitHub Actions: load the database and run the tests

  render.yaml           # deploy settings for Render (runs gunicorn in Backend)
  README.md
```

## Getting started on Windows

Needs Python 3.10+ (python.org, tick "Add python.exe to PATH" when installing) and MySQL 8
(MySQL Installer, "Server only" is enough; remember the root password you set).

Run these in the VS Code terminal (PowerShell).

1. Install packages

```
cd mini-bank
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r Backend/requirements.txt
```

If PowerShell says running scripts is disabled, skip the activate line and use
`.venv\Scripts\python` instead of `python` in every command below.

2. Create the database and app user. `mysql` is usually not on the PATH, so run it with its
full path (change 8.0 if your version is different):

```
& "C:\Program Files\MySQL\MySQL Server 8.0\bin\mysql.exe" -u root -p
```

Enter the root password, then at the `mysql>` prompt (run it from the project folder so
`Backend/database/schema.sql` is found):

```sql
SOURCE Backend/database/schema.sql;
CREATE USER 'minibank_user'@'localhost' IDENTIFIED BY 'your-password';
GRANT SELECT, INSERT, UPDATE, DELETE ON minibank.* TO 'minibank_user'@'localhost';
FLUSH PRIVILEGES;
EXIT;
```

3. Make the `.env` file

```
copy .env.example .env
python -c "import secrets; print(secrets.token_hex(32))"
```

Open `.env` in VS Code. Paste the printed value as `SECRET_KEY`, and set `DB_PASSWORD` to the
password from step 2. Leave the rest as it is.

4. Add demo data

```
python Backend/database/seed.py
```

5. Run

```
python Backend/app.py
```

Open http://127.0.0.1:5000 and press Ctrl+C to stop. Next time you only need the activate
line and `python Backend/app.py`. To reset the data, run `SOURCE Backend/database/schema.sql;` in
MySQL again and then `python Backend/database/seed.py`.

On Linux or macOS the steps are the same, except: activate with `source .venv/bin/activate`,
use `python3` to make the venv, `cp .env.example .env`, and open MySQL with `mysql -u root -p`.

## Running the tests

The tests need the database loaded and seeded (steps 2 and 4 above). Then:

```
pip install -r Backend/requirements-dev.txt
pytest Backend/tests/
```

GitHub Actions runs these same tests on every push. It starts a fresh MySQL, loads the
schema, seeds the demo data and runs `pytest`, so the badge at the top shows whether the
latest commit passed.

## Environment variables

Copy `.env.example` to `.env` and fill in your own values. `.env` is gitignored, so it is
never pushed.

| Variable      | Example      | What it is                                            |
|---------------|--------------|-------------------------------------------------------|
| SECRET_KEY    | (random hex) | Signs the session cookie. Generate your own.          |
| DB_HOST       | 127.0.0.1    | MySQL host                                             |
| DB_PORT       | 3306         | MySQL port                                            |
| DB_USER       | minibank_user| MySQL user the app logs in as                         |
| DB_PASSWORD   | (your own)   | Password for that user                                |
| DB_NAME       | minibank     | Database name                                         |
| DB_SSL        | 0            | 1 for a hosted database that needs SSL                |
| FLASK_DEBUG   | 1            | 1 while developing on your own machine                |
| COOKIE_SECURE | 0            | 1 to send the cookie only over https                  |
| BEHIND_PROXY  | 0            | 1 when running behind a host's proxy                  |
| FX_LIVE_RATES | 1            | 1 to refresh exchange rates from the live feed, 0 to keep saved rates |
| FX_RATES_URL  | (built-in)   | Override the rates feed URL (defaults to a free no-key service) |

## Demo accounts

Created by `seed.py`. The transaction PIN for every demo user is `1234`.

| Role     | Email             | Password    |
|----------|-------------------|-------------|
| Customer | priya@demo.local  | Priya@1234  |
| Customer | rahul@demo.local  | Rahul@1234  |
| Customer | ananya@demo.local | Ananya@1234 |
| Admin    | admin@demo.local  | Admin@1234  |

## Database tables

- **users** - one row per person, with login details, KYC fields and the PIN hash
- **accounts** - bank accounts, each with a number, UPI ID, balance and daily limit
- **transactions** - one row per money movement (the "what happened")
- **ledger_entries** - the matching DEBIT and CREDIT rows (the "how money moved")
- **audit_log** - security events such as logins and failed PINs
- **fixed_deposits** - deposits, with principal, rate, type and maturity amount
- **loans** - loans, with principal, rate, EMI amount and outstanding balance
- **loan_emis** - the repayment schedule, one row per month
- **bills** / **bill_shares** - a split expense and what each person owes on it
- **fx_rates** / **fx_holdings** - exchange rates and each user's foreign-currency balances
