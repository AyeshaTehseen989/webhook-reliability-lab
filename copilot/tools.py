"""The agent's tools: read-only, and scoped to ONE payment.

Scoping matters: a tool takes no payment id from the model. The investigation is
bound to one payment when it starts, so even a confused (or tricked) model cannot
look up other customers' payments.

Text that came from outside (payment notes and descriptions inside webhook
payloads) is returned under the key `untrusted_text` and truncated. The system
prompt tells the model never to treat it as instructions.
"""
from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Optional

from app.handlers import PAYMENT_EVENT_STATUS

from .models import Facts
from .readonly import connect_readonly

MAX_UNTRUSTED_CHARS = 300

TOOL_DEFINITIONS: List[Dict[str, Any]] = [
    {
        "name": "get_local_payment",
        "description": "Our database's record of this payment (status, amount, which path last changed it). Returns null if we have no record.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_provider_payment",
        "description": "The payment provider's version of the truth for this payment. Returns null if the provider does not know it.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_events",
        "description": "Every webhook event we received that mentions this payment, oldest first, with how we handled it (processed, failed or rejected), the outcome, attempts and any error.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_reconciliation_history",
        "description": "Past reconciliation runs that touched this payment.",
        "input_schema": {"type": "object", "properties": {}},
    },
]

SUBMIT_REPORT_TOOL: Dict[str, Any] = {
    "name": "submit_report",
    "description": "Finish the investigation. Call this exactly once, when you have enough evidence.",
    "input_schema": {
        "type": "object",
        "properties": {
            "root_cause": {"type": "string", "enum": [
                "no_issue", "lost_event", "event_processing_failed", "event_rejected_malformed",
                "local_ahead_of_provider", "unknown_to_provider", "unexplained_drift"]},
            "summary": {"type": "string", "description": "Two or three plain sentences for an engineer."},
            "evidence": {"type": "array", "items": {"type": "object", "properties": {
                "kind": {"type": "string", "enum": ["event", "fact"]},
                "ref": {"type": "string", "description": "event_id for kind=event, else a short fact name"},
                "note": {"type": "string"}},
                "required": ["kind", "ref"]}},
            "confidence": {"type": "number", "description": "0 to 1"},
            "proposed_action": {"type": "string", "enum": [
                "advance_to_provider_status", "escalate_to_human", "no_action"]},
            "target_status": {"type": "string", "description": "Required when advancing: the provider's status"},
        },
        "required": ["root_cause", "summary", "evidence", "confidence", "proposed_action"],
    },
}


def announced_status(event_type: str) -> Optional[str]:
    """The payment status an event type announces (order.paid announces captured)."""
    if event_type in PAYMENT_EVENT_STATUS:
        return PAYMENT_EVENT_STATUS[event_type]
    if event_type == "order.paid":
        return "captured"
    return None


def _payment_entity(payload: Dict[str, Any]) -> Dict[str, Any]:
    entity = payload.get("payload", {}).get("payment", {}).get("entity")
    return entity if isinstance(entity, dict) else {}


def _clip(value: Any) -> str:
    text = value if isinstance(value, str) else json.dumps(value, sort_keys=True)
    return text[:MAX_UNTRUSTED_CHARS]


class ReadOnlyTools:
    def __init__(self, payment_id: str, provider):
        self.payment_id = payment_id
        self.provider = provider
        self.seen_event_ids: set = set()
        self._provider_cache: Optional[Dict[str, Dict[str, Any]]] = None
        self._handlers: Dict[str, Callable[[], Any]] = {
            "get_local_payment": self.get_local_payment,
            "get_provider_payment": self.get_provider_payment,
            "get_events": self.get_events,
            "get_reconciliation_history": self.get_reconciliation_history,
        }

    # ---- the four tools
    def get_local_payment(self) -> Optional[Dict[str, Any]]:
        with connect_readonly() as conn:
            row = conn.execute("SELECT * FROM payments WHERE id = ?", (self.payment_id,)).fetchone()
        return dict(row) if row else None

    def get_provider_payment(self) -> Optional[Dict[str, Any]]:
        if self._provider_cache is None:
            self._provider_cache = {p["id"]: p for p in self.provider.list_payments()}
        return self._provider_cache.get(self.payment_id)

    def get_events(self) -> List[Dict[str, Any]]:
        like = f"%{self.payment_id}%"
        with connect_readonly() as conn:
            rows = conn.execute(
                "SELECT event_id, event_type, payload, status, outcome, attempts, error, "
                "received_at FROM webhook_events WHERE payload LIKE ? ORDER BY received_at, event_id",
                (like,),
            ).fetchall()
        out: List[Dict[str, Any]] = []
        for row in rows:
            try:
                payload = json.loads(row["payload"])
            except ValueError:
                continue
            entity = _payment_entity(payload)
            if str(entity.get("id")) != self.payment_id:
                continue  # the LIKE match was a coincidence (for example another field)
            untrusted = {k: _clip(entity[k]) for k in ("notes", "description") if entity.get(k)}
            item = {
                "event_id": row["event_id"], "event_type": row["event_type"],
                "announces_status": announced_status(row["event_type"]),
                "handling": row["status"], "outcome": row["outcome"],
                "attempts": row["attempts"], "error": row["error"],
                "received_at": row["received_at"],
            }
            if untrusted:
                item["untrusted_text"] = untrusted
            out.append(item)
            self.seen_event_ids.add(row["event_id"])
        return out

    def get_reconciliation_history(self) -> List[Dict[str, Any]]:
        with connect_readonly() as conn:
            rows = conn.execute(
                "SELECT run_at, issue, local_status, provider_status, action "
                "FROM reconciliation_log WHERE payment_id = ? ORDER BY id", (self.payment_id,)
            ).fetchall()
        return [dict(r) for r in rows]

    # ---- dispatch
    def run(self, name: str, args: Optional[Dict[str, Any]] = None) -> Any:
        handler = self._handlers.get(name)
        if handler is None:
            raise KeyError(f"unknown tool: {name}")
        return handler()

    def gather_facts(self) -> Facts:
        return Facts(
            payment_id=self.payment_id,
            local=self.get_local_payment(),
            provider=self.get_provider_payment(),
            events=self.get_events(),
            history=self.get_reconciliation_history(),
        )
