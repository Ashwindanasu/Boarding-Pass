"""
TeSePr database = XAMPP MySQL (MariaDB). Ellaa app-um (Portal, Boarding Pass, WhatsApp, Flown) idhai use pannum.

Settings (environment variable illana default - XAMPP default login):
    MYSQL_HOST=127.0.0.1  MYSQL_PORT=3306  MYSQL_USER=root  MYSQL_PASSWORD=  MYSQL_DATABASE=aeropass

phpMyAdmin-la paakka: http://localhost/phpmyadmin  ->  database "aeropass"

API:
    connect()                      -> PyMySQL connection (rows = dict)
    query(sql, params)             -> list of dict rows
    query_one(sql, params)         -> dict | None
    execute(sql, params, return_id=False) -> rowcount (illa INSERT-oda pudhu id)
    executemany(sql, rows)         -> rowcount
    ensure_database()              -> "aeropass" database illana create pannum
SQL-la '?' placeholder ezhudhalaam (pazhaya code maadhiri); idhu MySQL '%s'-aa maathidum.
"""
import envfile  # noqa: F401  (.env settings - first)
import os
import re
import threading

import pymysql
import pymysql.cursors

HOST = os.environ.get("MYSQL_HOST", "127.0.0.1")
PORT = int(os.environ.get("MYSQL_PORT", "3306"))
USER = os.environ.get("MYSQL_USER", "root")
PASSWORD = os.environ.get("MYSQL_PASSWORD", "")
DATABASE = os.environ.get("MYSQL_DATABASE", "aeropass")

_READY = False
_LOCK = threading.Lock()
_QMARK = re.compile(r"'(?:[^'\\]|\\.|'')*'|\?|%")


def _sql(sql: str) -> str:
    """'?' -> '%s', literal '%' -> '%%' (string literals-kkulla irukkura '?' thodaadhu)."""
    def sub(m):
        t = m.group(0)
        if t == "?":
            return "%s"
        if t == "%":
            return "%%"
        return t.replace("%", "%%")
    return _QMARK.sub(sub, sql)


def _raw(database: str | None):
    return pymysql.connect(host=HOST, port=PORT, user=USER, password=PASSWORD, database=database,
                           charset="utf8mb4", cursorclass=pymysql.cursors.DictCursor, autocommit=False,
                           connect_timeout=10)


def ensure_database() -> None:
    """XAMPP MySQL-la 'aeropass' database illana create (ore dhadava)."""
    global _READY
    if _READY:
        return
    with _LOCK:
        if _READY:
            return
        conn = _raw(None)
        try:
            with conn.cursor() as cur:
                cur.execute(f"CREATE DATABASE IF NOT EXISTS `{DATABASE}` "
                            "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
            conn.commit()
        finally:
            conn.close()
        _READY = True


def connect():
    ensure_database()
    return _raw(DATABASE)


def query(sql: str, params=()) -> list:
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute(_sql(sql), tuple(params or ()))
            rows = cur.fetchall()
        conn.commit()
        return list(rows)
    finally:
        conn.close()


def query_one(sql: str, params=()):
    rows = query(sql, params)
    return rows[0] if rows else None


def execute(sql: str, params=(), return_id: bool = False):
    conn = connect()
    try:
        with conn.cursor() as cur:
            n = cur.execute(_sql(sql), tuple(params or ()))
            new_id = cur.lastrowid
        conn.commit()
        return new_id if return_id else n
    finally:
        conn.close()


def executemany(sql: str, rows) -> int:
    rows = [tuple(r) for r in rows]
    if not rows:
        return 0
    conn = connect()
    try:
        with conn.cursor() as cur:
            n = cur.executemany(_sql(sql), rows)
        conn.commit()
        return n
    finally:
        conn.close()


def run_script(text: str) -> None:
    """';' vechu pirichu ovvoru statement-um (schema file). Comment lines skip."""
    body = "\n".join(l for l in text.splitlines() if not l.strip().startswith("--"))
    body = re.sub(r"/\*.*?\*/", "", body, flags=re.S)
    conn = connect()
    try:
        with conn.cursor() as cur:
            for stmt in (s.strip() for s in body.split(";")):
                if stmt:
                    cur.execute(stmt)
        conn.commit()
    finally:
        conn.close()
