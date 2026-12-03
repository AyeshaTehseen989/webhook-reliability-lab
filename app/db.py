"""SQLite access: schema, connections and a transaction helper.

SQLite is used on purpose: it ships with Python, so the project runs with no
setup, and its single-writer locking makes the idempotency logic easy to reason
about. README.md explains what changes when you move to PostgreSQL.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from .config import get_settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    id          TEXT PRIMARY KEY,
    amount      INTEGER NOT NULL,              -- paise (INR minor unit)
    currency    TEXT NOT NULL DEFAULT 'INR',
    status      TEXT NOT NULL DEFAULT 'created',   -- created | attempted | paid
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS payments (
    id          TEXT PRIMARY KEY,
    order_id    TEXT,
    amount      INTEGER NOT NULL,
    currency    TEXT NOT NULL DEFAULT 'INR',
    status      TEXT NOT NULL,                 -- created|authorized|failed|captured|refunded
    updated_at  TEXT NOT NULL,
    source      TEXT NOT NULL DEFAULT 'webhook'    -- webhook | reconciliation
);

-- One row per provider event. The PRIMARY KEY on event_id is what makes
-- duplicate deliveries harmless.
CREATE TABLE IF NOT EXISTS webhook_events (
    event_id     TEXT PRIMARY KEY,
    event_type   TEXT NOT NULL,
    payload      TEXT NOT NULL,
    status       TEXT NOT NULL,                -- processed | failed | rejected
    outcome      TEXT,                         -- created | advanced | ignored_stale | ...
    attempts     INTEGER NOT NULL DEFAULT 0,
    error        TEXT,
    received_at  TEXT NOT NULL,
    processed_at TEXT
);

-- Audit trail of everything the reconciliation job noticed or changed.
CREATE TABLE IF NOT EXISTS reconciliation_log (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    run_at          TEXT NOT NULL,
    payment_id      TEXT NOT NULL,
    issue           TEXT NOT NULL,
    local_status    TEXT,
    provider_status TEXT,
    action          TEXT NOT NULL
);
"""


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def init_db() -> None:
    """Create tables. Safe to call repeatedly."""
    conn = sqlite3.connect(get_settings().db_path, timeout=30, isolation_level=None)
    try:
        # WAL lets readers (GET endpoints) run while a writer is active.
        # The setting is stored in the database file, so we only set it here.
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
    finally:
        conn.close()


@contextmanager
def connect():
    """Open a connection, always close it.

    isolation_level=None turns off Python's implicit transactions, so the only
    transactions are the ones we start explicitly with transaction() below.
    timeout=30 means a writer waits up to 30s for the lock instead of failing.
    """
    conn = sqlite3.connect(get_settings().db_path, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def transaction(conn: sqlite3.Connection):
    """BEGIN IMMEDIATE ... COMMIT, or ROLLBACK if anything raises.

    IMMEDIATE takes the write lock up front, so two workers handling the same
    event cannot both pass the "have I seen this event?" check at once: the
    second one waits, then sees the first one's committed result.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")
