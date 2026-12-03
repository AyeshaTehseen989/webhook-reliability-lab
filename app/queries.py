"""Read-only queries used by the GET endpoints and by the tests."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from .db import connect


def get_order(order_id: str) -> Optional[Dict[str, Any]]:
    with connect() as conn:
        order = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        if order is None:
            return None
        payments = conn.execute(
            "SELECT * FROM payments WHERE order_id = ? ORDER BY updated_at", (order_id,)
        ).fetchall()
        result = dict(order)
        result["payments"] = [dict(p) for p in payments]
        return result


def list_payments() -> List[Dict[str, Any]]:
    with connect() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM payments ORDER BY id").fetchall()]


def list_events(limit: int = 100) -> List[Dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT event_id, event_type, status, outcome, attempts, error, received_at, processed_at "
            "FROM webhook_events ORDER BY received_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]


def list_reconciliation_log(limit: int = 200) -> List[Dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM reconciliation_log ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]
