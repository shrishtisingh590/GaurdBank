# Creates the database and tables from schema.sql using the settings in .env.
# Use it for a hosted database (needs a user that can create tables).
# Locally, loading schema.sql with SOURCE as in the README is enough.
#   python database/init_db.py
# WARNING: this drops the existing guardbank tables.
import os
import sys

# the app modules (db.py etc.) live in the Backend folder above
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from db import connect

SCHEMA = os.path.join(os.path.dirname(__file__), "schema.sql")


def main():
    with open(SCHEMA, encoding="utf-8") as f:
        # remove comment lines, then split into single statements
        lines = [line for line in f if not line.strip().startswith("--")]
    statements = [s.strip() for s in "".join(lines).split(";") if s.strip()]

    conn = connect(use_database=False)
    with conn.cursor() as cur:
        for sql in statements:
            cur.execute(sql)
    conn.commit()
    conn.close()
    print(f"Ran {len(statements)} statements from schema.sql")


if __name__ == "__main__":
    main()
