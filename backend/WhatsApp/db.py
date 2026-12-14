"""WhatsApp Sender database = XAMPP MySQL/MariaDB (database "aeropass"), via the
shared project helper dbconn.py. View the data at http://localhost/phpmyadmin.

SQL may use '?' placeholders (dbconn converts them to MySQL '%s')."""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import dbconn  # noqa: E402

SCHEMA_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema_mysql.sql")


def get_connection():
    """PyMySQL connection to the aeropass database (rows are dicts)."""
    return dbconn.connect()


def init_db():
    """Creates the WhatsApp tables in MySQL if missing (safe to re-run)."""
    with open(SCHEMA_FILE, encoding="utf-8") as fh:
        dbconn.run_script(fh.read())


def query_all(sql, params=()):
    """Run a SELECT query and return rows as dictionaries."""
    return dbconn.query(sql, params)


def query_one(sql, params=()):
    return dbconn.query_one(sql, params)


def execute(sql, params=(), return_id=False):
    """Run an INSERT/UPDATE/DELETE; return_id=True returns the new AUTO_INCREMENT id."""
    result = dbconn.execute(sql, params, return_id=return_id)
    return result if return_id else None


try:
    init_db()
except Exception as exc:
    # Don't crash on import: the app opens and every API call returns a clear
    # "cannot connect to database" message instead.
    print(f"WARNING: could not connect to MySQL ({dbconn.HOST}:{dbconn.PORT}/{dbconn.DATABASE}): {exc}")
