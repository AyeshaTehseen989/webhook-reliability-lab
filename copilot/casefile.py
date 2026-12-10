"""The "case file" for one payment: what the provider sent vs what we recorded.

Drives the two-lane timeline in the UI. For each event the provider SHOULD have sent
on the way to its current status, we show whether it arrived and how we handled it.
"""
from __future__ import annotations

from typing import Any, Dict, List

from .tools import ReadOnlyTools

EXPECTED_SEQUENCE = {"captured": ["authorized", "captured"], "failed": ["failed"],
                     "authorized": ["authorized"], "refunded": ["authorized", "captured", "refunded"],
                     "created": []}
_PREFERENCE = {"processed": 0, "failed": 1, "rejected": 2}


def case_view(payment_id: str, provider: Any) -> Dict[str, Any]:
    facts = ReadOnlyTools(payment_id, provider).gather_facts()
    expected = EXPECTED_SEQUENCE.get(facts.provider_status or "", [])
    steps: List[Dict[str, Any]] = []
    used = set()
    for status in expected:
        matches = sorted((e for e in facts.events if e["announces_status"] == status),
                         key=lambda e: _PREFERENCE.get(e["handling"], 9))
        if matches:
            e = matches[0]
            used.add(e["event_id"])
            steps.append({"status": status, "state": e["handling"], "event_id": e["event_id"],
                          "attempts": e["attempts"], "error": e["error"], "received_at": e["received_at"]})
        else:
            steps.append({"status": status, "state": "missing", "event_id": None,
                          "attempts": 0, "error": None, "received_at": None})
    others = [e for e in facts.events if e["event_id"] not in used]
    return {"payment_id": payment_id, "local": facts.local, "provider": facts.provider,
            "steps": steps, "other_events": others, "history": facts.history}
