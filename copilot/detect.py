"""Find incidents: payments where our records and the provider's disagree.

Read-only. This mirrors the comparison app/reconcile.py makes, but changes nothing:
the copilot's job is to explain the mismatch, not to fix it behind anyone's back.
"""
from __future__ import annotations

from typing import Any, Dict, List

from app.state import payment_advances

from .readonly import connect_readonly


def detect_incidents(provider) -> List[Dict[str, Any]]:
    provider_payments = {p["id"]: p for p in provider.list_payments()}
    with connect_readonly() as conn:
        local = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM payments").fetchall()}

    incidents: List[Dict[str, Any]] = []
    for pid, prov in provider_payments.items():
        mine = local.get(pid)
        if mine is None:
            issue = "missing_locally"
        elif mine["status"] == prov["status"]:
            continue
        elif payment_advances(mine["status"], prov["status"]):
            issue = "behind_provider"
        else:
            issue = "ahead_of_provider"
        incidents.append({"payment_id": pid, "issue": issue,
                          "local_status": mine["status"] if mine else None,
                          "provider_status": prov["status"], "amount": prov["amount"]})
    for pid, mine in local.items():
        if pid not in provider_payments:
            incidents.append({"payment_id": pid, "issue": "unknown_to_provider",
                              "local_status": mine["status"], "provider_status": None,
                              "amount": mine["amount"]})
    incidents.sort(key=lambda i: i["payment_id"])
    return incidents
