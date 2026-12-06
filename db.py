"""SQLite 连接、表结构初始化及显式写事务。"""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from flask import Flask, current_app, g


SCHEMA_FILE = Path(__file__).with_name("schema.sql")


def connect(path: Path | str) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=5)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA foreign_keys = ON")
    except BaseException:
        conn.close()
        raise
    return conn


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE_PATH"])
    return g.db


def close_db(_error: BaseException | None = None) -> None:
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def init_app(app: Flask) -> None:
    app.teardown_appcontext(close_db)


def init_db(conn: sqlite3.Connection | None = None) -> None:
    if conn is None:
        conn = get_db()
    if conn.in_transaction:
        raise RuntimeError("请在写事务之外初始化数据库")

    schema = SCHEMA_FILE.read_text(encoding="utf-8")
    with conn:
        conn.executescript(f"BEGIN IMMEDIATE;\n{schema}\nCOMMIT;")


@contextmanager
def tx(conn: sqlite3.Connection | None = None) -> Iterator[sqlite3.Connection]:
    if conn is None:
        conn = get_db()
    conn.execute("BEGIN IMMEDIATE")
    with conn:
        yield conn


@contextmanager
def read() -> Iterator[sqlite3.Connection]:
    """Keep related queries on the same SQLite snapshot."""
    conn = get_db()
    conn.execute("BEGIN")
    with conn:
        yield conn


def get_member(member_id: int) -> sqlite3.Row | None:
    return get_db().execute(
        "SELECT * FROM member WHERE id = ?", (member_id,)
    ).fetchone()


def get_member_by_username(username: str) -> sqlite3.Row | None:
    return get_db().execute(
        "SELECT * FROM member WHERE username = ?", (username,)
    ).fetchone()
