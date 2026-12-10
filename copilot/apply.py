"""Approve or reject a proposal. This is the ONLY place the copilot changes data.

Approving never runs anything the AI wrote. It re-checks the policy against fresh
facts (the world may have changed since the investigation), then applies the
provider's current status using the lab's own apply_payment_status(), the exact
function webhooks and reconciliation use. So it cannot break a rule they follow.
"""
from __future__ import annotations

import json
from typing import Any, Dict

from app.db import connect, transaction, utcnow
from app.handlers import apply_payment_status
from app.providers import get_provider

from . import store
from .config import get_copilot_settings
from .models import Report
from .policy import check
from .tools import ReadOnlyTools


class ApprovalError(Exception):
    def __init__(self, code: int, message: str, reasons=None):
        super().__init__(message)
        self.code, self.message, self.reasons = code, message, reasons or []


def approve(investigation_id: str, provider: Any = None) -> Dict[str, Any]:
    inv = store.get(investigation_id)
    if inv is None:
        raise ApprovalError(404, "investigation not found")
    if inv["status"] == "applied":
        return inv  # approving twice is harmless: same answer, nothing applied again
    if inv["status"] != "awaiting_approval":
        raise ApprovalError(409, f"nothing to approve (status is {inv['status']})")

    settings = get_copilot_settings()
    if provider is None:
        try:
            provider = get_provider(settings.provider)
        except SystemExit as exc:
            raise ApprovalError(502, str(exc))
    report = Report.model_validate(inv["report"])
    payment_id = inv["payment_id"]

    facts = ReadOnlyTools(payment_id, provider).gather_facts()
    seen = {e["event_id"] for e in facts.events}
    decision = check(report, facts, seen, settings.min_confidence)
    if not decision.allowed or decision.effective_action != "advance_to_provider_status":
        store.mark(investigation_id, "stale", utcnow(), "; ".join(decision.reasons))
        raise ApprovalError(409, "The records changed since this investigation, so the fix was not applied.",
                            decision.reasons)

    prov = facts.provider
    with connect() as conn:
        with transaction(conn):
            row = conn.execute("SELECT status FROM payments WHERE id = ?", (payment_id,)).fetchone()
            if (row["status"] if row else None) != facts.local_status:
                raise ApprovalError(409, "The payment changed while approving; try again.")
            result = apply_payment_status(
                conn, payment_id=payment_id, order_id=prov.get("order_id"), amount=int(prov["amount"]),
                currency=prov.get("currency", "INR"), status=report.target_status, source="copilot")
            if result not in ("created", "advanced"):
                raise ApprovalError(409, f"The fix was not applied ({result}).")
            action = "copilot_inserted" if result == "created" else "copilot_advanced"
            now = utcnow()
            conn.execute(
                "INSERT INTO reconciliation_log (run_at, payment_id, issue, local_status, provider_status, action) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (now, payment_id, report.root_cause, facts.local_status, facts.provider_status, action))
            apply_result = {"action": action, "from": facts.local_status, "to": report.target_status}
            conn.execute(
                "UPDATE copilot_investigations SET status = 'applied', decided_at = ?, apply_result = ? WHERE id = ?",
                (now, json.dumps(apply_result), investigation_id))
    return store.get(investigation_id)


def reject(investigation_id: str, note: str = "") -> Dict[str, Any]:
    inv = store.get(investigation_id)
    if inv is None:
        raise ApprovalError(404, "investigation not found")
    if inv["status"] not in ("awaiting_approval", "needs_human"):
        raise ApprovalError(409, f"cannot dismiss (status is {inv['status']})")
    store.mark(investigation_id, "rejected", utcnow(), note[:300] or None)
    return store.get(investigation_id)
