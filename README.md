# mini-bank
A small banking web app in Flask and MySQL with user accounts, a double-entry ledger and safe transfers. Built as a local lab for practising web app security testing.

**Lab use only.** The app listens on `127.0.0.1`, so only your own computer can open it. Do not deploy it on a public server, and only test systems you own.
## Features so far

- Register, log in and log out, with passwords hashed using werkzeug (scrypt)
- Each new customer gets a savings account with an account number and a UPI-style ID
- Dashboard with balances and recent activity
- Send money between accounts
- Double-entry ledger: every transfer writes a DEBIT and a CREDIT entry
- Transfers run inside one MySQL transaction with row locks and rollback, so a failure never leaves money half-moved
- CSRF token on every form, session cookie set to HttpOnly and SameSite=Lax
- Audit log of registrations, logins, logouts and transfers
- KYC fields on users (status, PAN, date of birth, address)

## Tech stack

| Layer    | Tech                            |
|----------|---------------------------------|
| Frontend | HTML, CSS, Jinja2 templates     |
| Backend  | Python 3, Flask                 |
| Database | MySQL 8 (MariaDB 10.5+ also works) via PyMySQL |

## Project structure

```
mini-bank/
├── app.py            # creates the Flask app, CSRF check, security headers, runs the server
├── config.py         # reads settings from .env
├── db.py             # one MySQL connection per request
├── auth.py           # register, login, logout
├── bank.py           # dashboard and send-money pages
├── ledger.py         # money movement: double-entry transfer with rollback
├── helpers.py        # login_required, CSRF token, audit log
├── seed.py           # fake demo data
├── schema.sql        # all tables, keys and constraints
├── requirements.txt
├── .env.example      # copy to .env and fill in
├── templates/        # HTML pages
└── static/style.css
```

## Run it locally (VS Code)

You need **Python 3.10+**, **MySQL 8** (MySQL Community Server on Windows, or `mysql-server` / `mariadb-server` on Linux) and **Git**.

### 1. Clone and open in VS Code

```
git clone https://github.com/shrishtisingh590/mini-bank.git
cd mini-bank
code .
```

Open a terminal in VS Code with **Terminal > New Terminal**.

### 2. Create a virtual environment and install packages

Windows:

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

Linux:

```
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

If PowerShell refuses to run the activate script, pick **Command Prompt** from the terminal dropdown in VS Code and run the same commands there.

### 3. Create the database and a database user

Log in to MySQL as root from the project folder:

```
mysql -u root -p
```

(On Linux with a fresh install you may need `sudo mysql` instead.)

Then run these inside the MySQL prompt. Pick your own password:

```sql
SOURCE schema.sql;
CREATE USER 'minibank_user'@'localhost' IDENTIFIED BY 'your-db-password';
GRANT SELECT, INSERT, UPDATE, DELETE ON minibank.* TO 'minibank_user'@'localhost';
FLUSH PRIVILEGES;
EXIT;
```

`schema.sql` creates the `minibank` database and its tables. The app user only gets read and write rights on rows, not the right to drop or change tables.

### 4. Create your .env file

Windows: `copy .env.example .env`
Linux: `cp .env.example .env`

Open `.env` and set:

- `SECRET_KEY`: run `python -c "import secrets; print(secrets.token_hex(32))"` and paste the result
- `DB_PASSWORD`: the password you chose in step 3

### 5. Add demo data (optional)

```
python seed.py
```

This adds fake users you can log in with:

| Email              | Password     |
|--------------------|--------------|
| priya@demo.local   | Priya@1234   |
| rahul@demo.local   | Rahul@1234   |
| ananya@demo.local  | Ananya@1234  |
| admin@demo.local   | Admin@1234   |

To start fresh, run `SOURCE schema.sql;` in MySQL again, then `python seed.py`.

### 6. Run the app

```
python app.py
```

Open http://127.0.0.1:5000 in your browser. Press `Ctrl+C` in the terminal to stop it.

## Common problems

- **`RuntimeError: Set SECRET_KEY in your .env file`**: the `.env` file is missing, or `SECRET_KEY` is still `change-me`.
- **`Access denied for user 'minibank_user'@'127.0.0.1'`**: MySQL sees the connection as coming from `127.0.0.1`, not `localhost`. Either set `DB_HOST=localhost` in `.env`, or also run the `CREATE USER` and `GRANT` lines with `'minibank_user'@'127.0.0.1'`.
- **`Can't connect to MySQL server on '127.0.0.1'`**: MySQL is not running. On Windows start the MySQL80 service from Services; on Linux run `sudo systemctl start mysql` (or `mariadb`).
- **`Unknown database 'minibank'`**: step 3 was skipped, so run `SOURCE schema.sql;` again.
- **`ModuleNotFoundError: No module named 'flask'`**: the virtual environment isn't active, so activate it again (step 2).

## Roadmap

- UPI-style pay-by-ID with daily limits and a transaction PIN
- Fraud rules for large, rapid or late-night transfers
- Account statements and KYC update page
- A deliberately vulnerable build for practising VAPT (Nmap, Burp Suite, sqlmap, Metasploit), with a write-up of each finding and the patched version
