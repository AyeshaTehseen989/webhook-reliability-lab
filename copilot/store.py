"""Saving investigations. Table is created on first use, so app/db.py stays untouched."""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from app.db import connect

SCHEMA = """
CREATE TABLE IF NOT EXISTS copilot_investigations (
    id            TEXT PRIMARY KEY,
    payment_id    TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    mode          TEXT NOT NULL,
    model         TEXT,
    status        TEXT NOT NULL,   -- awaiting_approval | needs_human | no_issue | applied | rejected | stale
    report        TEXT,
    policy        TEXT,
    trace         TEXT NOT NULL,
    usage         TEXT NOT NULL,
    error         TEXT,
    duration_ms   INTEGER,
    ungrounded    TEXT,
    decided_at    TEXT,
    decision_note TEXT,
    apply_result  TEXT
);
CREATE INDEX IF NOT EXISTS idx_copilot_payment ON copilot_investigations(payment_id, created_at);
"""
JSON_COLUMNS = ("report", "policy", "trace", "usage", "ungrounded", "apply_result")


def ensure_schema(conn) -> None:
    conn.executescript(SCHEMA)


def _row_to_dict(row) -> Dict[str, Any]:
    out = dict(row)
    for col in JSON_COLUMNS:
        out[col] = json.loads(out[col]) if out.get(col) else None
    return out


def save(record: Dict[str, Any]) -> None:
    with connect() as conn:
        ensure_schema(conn)
        conn.execute(
            "INSERT INTO copilot_investigations (id, payment_id, created_at, mode, model, status, "
            "report, policy, trace, usage, error, duration_ms, ungrounded) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (record["id"], record["payment_id"], record["created_at"], record["mode"], record.get("model"),
             record["status"], json.dumps(record.get("report")), json.dumps(record.get("policy")),
             json.dumps(record["trace"]), json.dumps(record["usage"]), record.get("error"),
             record.get("duration_ms"), json.dumps(record.get("ungrounded") or [])),
        )


def get(investigation_id: str) -> Optional[Dict[str, Any]]:
    with connect() as conn:
        ensure_schema(conn)
        row = conn.execute("SELECT * FROM copilot_investigations WHERE id = ?", (investigation_id,)).fetchone()
    return _row_to_dict(row) if row else None


def list_recent(limit: int = 100) -> List[Dict[str, Any]]:
    with connect() as conn:
        ensure_schema(conn)
        rows = conn.execute("SELECT * FROM copilot_investigations ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    return [_row_to_dict(r) for r in rows]


def latest_by_payment() -> Dict[str, Dict[str, str]]:
    """payment_id -> {id, status} of its newest investigation."""
    with connect() as conn:
        ensure_schema(conn)
        rows = conn.execute(
            "SELECT id, payment_id, status FROM copilot_investigations ORDER BY created_at ASC, rowid ASC"
        ).fetchall()
    return {r["payment_id"]: {"id": r["id"], "status": r["status"]} for r in rows}


def mark(investigation_id: str, status: str, decided_at: str, note: Optional[str] = None) -> None:
    with connect() as conn:
        ensure_schema(conn)
        conn.execute("UPDATE copilot_investigations SET status = ?, decided_at = ?, decision_note = ? WHERE id = ?",
                     (status, decided_at, note, investigation_id))
