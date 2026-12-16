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

## Setup (Windows)

Needs Python 3.10+ (python.org, tick "Add python.exe to PATH" when installing) and MySQL 8 (MySQL Installer, "Server only" is enough; remember the root password you set).

Run these in the VS Code terminal (PowerShell).

1. Clone and install packages

```
git clone https://github.com/shrishtisingh590/mini-bank.git
cd mini-bank
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

If PowerShell says running scripts is disabled, skip the activate line and use `.venv\Scripts\python` instead of `python` in every command below (for example `.venv\Scripts\python -m pip install -r requirements.txt`).

2. Create the database and app user. `mysql` is usually not on the PATH on Windows, so run it with its full path (change 8.0 if your version is different):

```
& "C:\Program Files\MySQL\MySQL Server 8.0\bin\mysql.exe" -u root -p
```

Enter the root password, then at the `mysql>` prompt (run it from the project folder so `schema.sql` is found):

```sql
SOURCE schema.sql;
CREATE USER 'minibank_user'@'localhost' IDENTIFIED BY 'your-password';
GRANT SELECT, INSERT, UPDATE, DELETE ON minibank.* TO 'minibank_user'@'localhost';
FLUSH PRIVILEGES;
EXIT;
```

`schema.sql` creates the `minibank` database and the tables. The CREATE USER lines make the user the app logs in with.

3. Make the `.env` file

```
copy .env.example .env
python -c "import secrets; print(secrets.token_hex(32))"
```

Open `.env` in VS Code. Paste the printed value as `SECRET_KEY`, and set `DB_PASSWORD` to the password from step 2. Leave the rest as it is.

4. Add demo data (optional)

```
python seed.py
```

Demo users: `priya@demo.local` / `Priya@1234`, `rahul@demo.local` / `Rahul@1234`, `ananya@demo.local` / `Ananya@1234`

5. Run

```
python app.py
```

Open http://127.0.0.1:5000 and press Ctrl+C in the terminal to stop.

Next time you only need: open the folder in VS Code, `.venv\Scripts\Activate.ps1`, `python app.py`.

To reset the data, run `SOURCE schema.sql;` in MySQL again and then `python seed.py`.

On Linux or macOS the steps are the same, except: activate with `source .venv/bin/activate`, use `python3` to create the venv, `cp .env.example .env`, and open MySQL with `mysql -u root -p` (or `sudo mysql`).

## Troubleshooting

- `mysql : The term 'mysql' is not recognized`: use the full path from step 2.
- `Can't connect to MySQL server on '127.0.0.1'`: MySQL isn't running. Open Services, find MySQL80 and start it.
- `Access denied for user 'minibank_user'@'localhost'`: `DB_PASSWORD` in `.env` doesn't match the one in CREATE USER.
- `Access denied for user 'minibank_user'@'127.0.0.1'`: set `DB_HOST=localhost` in `.env`.
- `Unknown database 'minibank'`: `SOURCE schema.sql;` wasn't run, or MySQL was opened from another folder. Use the full path, e.g. `SOURCE C:/Users/you/mini-bank/schema.sql;`
- `RuntimeError: Set SECRET_KEY in your .env file`: `.env` is missing or `SECRET_KEY` is still `change-me`.
- `ModuleNotFoundError: No module named 'flask'`: the venv isn't active, so activate it again.

## To do

- UPI payments with daily limit and PIN
- Fraud checks
- Statements and KYC page
- Vulnerable version for testing + fixed version
