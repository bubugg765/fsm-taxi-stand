"""SQLite storage for the stand: users (tokens), orders, command instances."""

from __future__ import annotations

import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from typing import Any, Iterator, Optional

DB_PATH = os.environ.get("STAND_DB", os.path.join(os.path.dirname(__file__), "..", "stand.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    role       TEXT NOT NULL,
    phone      TEXT UNIQUE,
    core_u_id  INTEGER,
    token      TEXT UNIQUE,
    u_hash     TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS orders (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    state         TEXT NOT NULL DEFAULT 'order_created',
    core_order_id INTEGER,
    b_state       INTEGER,
    c_state       INTEGER,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at    TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at    TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS commands (
    command_id   TEXT PRIMARY KEY,
    instance_id  INTEGER NOT NULL UNIQUE,
    intent       TEXT NOT NULL,
    order_id     INTEGER,
    actor_user_id INTEGER,
    actor_role   TEXT,
    status       TEXT NOT NULL,
    error        TEXT,
    error_code   TEXT,
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at   TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at   TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_commands_status ON commands(status);
CREATE TABLE IF NOT EXISTS fsm_errors_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id   INTEGER,
    action     TEXT,
    reason     TEXT,
    user_id    INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS fsm_history (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id   INTEGER NOT NULL,
    action     TEXT NOT NULL,
    from_state TEXT NOT NULL,
    to_state   TEXT NOT NULL,
    user_id    INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def init() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(DB_PATH, timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=15000")
        yield conn
    finally:
        conn.close()


def now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def new_instance_id(conn: sqlite3.Connection) -> int:
    """instanceId монотонно растёт: фронт требует положительное целое."""
    row = conn.execute("SELECT COALESCE(MAX(CAST(instance_id AS INTEGER)), 0) AS m FROM commands").fetchone()
    return int(row["m"]) + 1


def user_by_token(conn: sqlite3.Connection, token: str) -> Optional[sqlite3.Row]:
    return conn.execute("SELECT * FROM users WHERE token = ?", (token,)).fetchone()


def upsert_user(conn: sqlite3.Connection, *, role: str, phone: str, core_u_id: int, token: str, u_hash: str) -> None:
    conn.execute(
        """INSERT INTO users (role, phone, core_u_id, token, u_hash) VALUES (?,?,?,?,?)
           ON CONFLICT(phone) DO UPDATE SET role=excluded.role, core_u_id=excluded.core_u_id,
           token=excluded.token, u_hash=excluded.u_hash""",
        (role, phone, core_u_id, token, u_hash),
    )


def get_order(conn: sqlite3.Connection, order_id: int) -> Optional[sqlite3.Row]:
    return conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()


def create_order(conn: sqlite3.Connection, *, core_order_id: Optional[int], b_state: Optional[int]) -> int:
    cur = conn.execute(
        "INSERT INTO orders (core_order_id, b_state) VALUES (?, ?)", (core_order_id, b_state)
    )
    return int(cur.lastrowid)


def set_order_state(
    conn: sqlite3.Connection,
    order_id: int,
    *,
    action: str,
    to_state: str,
    from_state: str,
    user_id: Optional[int],
    b_state: Optional[int] = None,
) -> None:
    conn.execute(
        "UPDATE orders SET state = ?, updated_at = ?, b_state = COALESCE(?, b_state) WHERE id = ?",
        (to_state, now(), b_state, order_id),
    )
    conn.execute(
        "INSERT INTO fsm_history (order_id, action, from_state, to_state, user_id) VALUES (?,?,?,?,?)",
        (order_id, action, from_state, to_state, user_id),
    )


def log_error(conn: sqlite3.Connection, *, order_id: Optional[int], action: str, reason: str, user_id: Optional[int]) -> None:
    conn.execute(
        "INSERT INTO fsm_errors_log (order_id, action, reason, user_id) VALUES (?,?,?,?)",
        (order_id, action, reason, user_id),
    )
