"""A database connection that physically cannot write.

PRAGMA query_only = ON makes SQLite refuse every INSERT/UPDATE/DELETE on this
connection. The agent's tools use ONLY this connection, so "the AI cannot change
anything" is enforced by the database itself, not just by good intentions.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager

from app.config import get_settings


@contextmanager
def connect_readonly():
    conn = sqlite3.connect(get_settings().db_path, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    try:
        yield conn
    finally:
        conn.close()
