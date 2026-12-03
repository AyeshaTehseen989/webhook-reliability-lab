"""Business logic: turn a provider event into database changes.

Everything here receives an open connection that is ALREADY inside a transaction
(started by ingest.py). That is what lets a failure anywhere roll back the whole
event, so we never end up with half-applied state.
"""
from __future__ import annotations

import sqlite3
from typing import Any, Dict, Optional

from .db import utcnow
from .state import (
    PAYMENT_RANK,
    PAYMENT_TO_ORDER_STATUS,
    order_advances,
    payment_advances,
)

# Event type -> the payment status that event announces.
PAYMENT_EVENT_STATUS = {
    "payment.authorized": "authorized",
    "payment.captured": "captured",
    "payment.failed": "failed",
}


class MalformedEventError(ValueError):
    """The event is permanently unusable (missing fields).

    Retrying will never help, so the webhook endpoint answers 400 instead of 500.
    A 500 would make the provider retry the same broken event again and again.
    """


def _dig(payload: Dict[str, Any], *path: str) -> Dict[str, Any]:
    node: Any = payload
    for key in path:
        if not isinstance(node, dict) or key not in node:
            raise MalformedEventError("missing field: " + ".".join(path))
        node = node[key]
    if not isinstance(node, dict):
        raise MalformedEventError("expected object at: " + ".".join(path))
    return node


def advance_order(
    conn: sqlite3.Connection, order_id: str, amount: int, currency: str, new_status: str
) -> bool:
    """Move an order forward (never backward). Creates a placeholder if unknown.

    Returns True if the row changed. A placeholder is needed because a webhook can
    legitimately arrive for an order our database has not seen yet.
    """
    now = utcnow()
    row = conn.execute("SELECT status FROM orders WHERE id = ?", (order_id,)).fetchone()
    if row is None:
        conn.execute(
            "INSERT INTO orders (id, amount, currency, status, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (order_id, amount, currency, new_status, now, now),
        )
        return True
    if order_advances(row["status"], new_status):
        conn.execute(
            "UPDATE orders SET status = ?, updated_at = ? WHERE id = ?",
            (new_status, now, order_id),
        )
        return True
    return False


def apply_payment_status(
    conn: sqlite3.Connection,
    *,
    payment_id: str,
    order_id: Optional[str],
    amount: int,
    currency: str,
    status: str,
    source: str,
) -> str:
    """Apply a payment status if (and only if) it is forward progress.

    Shared by the webhook path AND the reconciliation job, so both follow exactly
    the same rules. Returns: created | advanced | ignored_stale | ignored_unknown_status
    """
    if status not in PAYMENT_RANK:
        return "ignored_unknown_status"

    now = utcnow()
    row = conn.execute("SELECT status FROM payments WHERE id = ?", (payment_id,)).fetchone()

    if row is None:
        conn.execute(
            "INSERT INTO payments (id, order_id, amount, currency, status, updated_at, source) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (payment_id, order_id, amount, currency, status, now, source),
        )
        outcome = "created"
    elif payment_advances(row["status"], status):
        conn.execute(
            "UPDATE payments SET status = ?, order_id = COALESCE(?, order_id), "
            "updated_at = ?, source = ? WHERE id = ?",
            (status, order_id, now, source, payment_id),
        )
        outcome = "advanced"
    else:
        return "ignored_stale"

    order_status = PAYMENT_TO_ORDER_STATUS.get(status)
    if order_id and order_status:
        advance_order(conn, order_id, amount, currency, order_status)
    return outcome


def process_event(conn: sqlite3.Connection, event_type: str, payload: Dict[str, Any]) -> str:
    """Dispatch one event. Returns a short outcome string for the audit table."""
    if event_type in PAYMENT_EVENT_STATUS:
        entity = _dig(payload, "payload", "payment", "entity")
        try:
            return apply_payment_status(
                conn,
                payment_id=str(entity["id"]),
                order_id=entity.get("order_id"),
                amount=int(entity["amount"]),
                currency=str(entity.get("currency", "INR")),
                status=PAYMENT_EVENT_STATUS[event_type],
                source="webhook",
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise MalformedEventError(f"bad payment entity: {exc}") from exc

    if event_type == "order.paid":
        order = _dig(payload, "payload", "order", "entity")
        try:
            order_id = str(order["id"])
            amount = int(order["amount"])
            currency = str(order.get("currency", "INR"))
        except (KeyError, TypeError, ValueError) as exc:
            raise MalformedEventError(f"bad order entity: {exc}") from exc

        changed = False
        payment = payload.get("payload", {}).get("payment", {}).get("entity")
        if isinstance(payment, dict) and "id" in payment:
            result = apply_payment_status(
                conn,
                payment_id=str(payment["id"]),
                order_id=order_id,
                amount=int(payment.get("amount", amount)),
                currency=str(payment.get("currency", currency)),
                status="captured",
                source="webhook",
            )
            changed = result in ("created", "advanced")
        changed = advance_order(conn, order_id, amount, currency, "paid") or changed
        return "advanced" if changed else "ignored_stale"

    # We still store the event (so nothing is silently lost) but do nothing with it.
    return "ignored_unsupported_event"
