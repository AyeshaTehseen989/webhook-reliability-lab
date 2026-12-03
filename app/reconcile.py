"""Reconciliation: repair what webhooks missed.

Webhooks can be lost (your server was down past the provider's retry window, a bug
returned 200 without saving, ...). So we periodically ask the provider "what is the
status of every payment?" and compare it with our database.

For each provider payment:
  * missing locally          -> insert it                      (fixed)
  * local is behind          -> advance it                     (fixed)
  * local equals provider    -> nothing                        (in sync)
  * local is AHEAD           -> flag only, never rewind        (flagged)
For each local payment the provider does not know -> flag only (flagged).

"Flag only" matters: if the data disagrees in a way we cannot explain, a human
should look. Silently overwriting would hide the bug that caused it.

Fixes go through apply_payment_status(), the same function the webhook path uses,
so reconciliation can never apply a rule the webhooks would not.
"""
from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List

from .db import connect, init_db, transaction, utcnow
from .handlers import apply_payment_status
from .providers import get_provider
from .state import payment_advances


@dataclass
class ReconcileReport:
    checked: int = 0
    in_sync: int = 0
    fixed: int = 0
    flagged: int = 0
    details: List[Dict[str, Any]] = field(default_factory=list)


def _log(conn, run_at, payment_id, issue, local_status, provider_status, action) -> None:
    conn.execute(
        "INSERT INTO reconciliation_log "
        "(run_at, payment_id, issue, local_status, provider_status, action) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (run_at, payment_id, issue, local_status, provider_status, action),
    )


def reconcile(provider, check_orphans: bool = True) -> ReconcileReport:
    run_at = utcnow()
    report = ReconcileReport()
    provider_payments = provider.list_payments()
    seen = set()

    with connect() as conn:
        for p in provider_payments:
            seen.add(p["id"])
            report.checked += 1
            with transaction(conn):
                local = conn.execute(
                    "SELECT status FROM payments WHERE id = ?", (p["id"],)
                ).fetchone()
                local_status = local["status"] if local else None

                if local_status == p["status"]:
                    report.in_sync += 1
                    continue

                if local_status is None or payment_advances(local_status, p["status"]):
                    issue = "missing_locally" if local_status is None else "behind_provider"
                    result = apply_payment_status(
                        conn,
                        payment_id=p["id"],
                        order_id=p.get("order_id"),
                        amount=int(p["amount"]),
                        currency=p.get("currency", "INR"),
                        status=p["status"],
                        source="reconciliation",
                    )
                    if result in ("created", "advanced"):
                        action = "inserted" if result == "created" else "advanced"
                        report.fixed += 1
                    else:
                        action = "flagged"  # e.g. provider reported a status we do not model
                        report.flagged += 1
                else:
                    issue, action = "ahead_of_provider", "flagged"
                    report.flagged += 1

                _log(conn, run_at, p["id"], issue, local_status, p["status"], action)
                report.details.append(
                    {"payment_id": p["id"], "issue": issue, "local": local_status,
                     "provider": p["status"], "action": action}
                )

        if check_orphans:
            with transaction(conn):
                for row in conn.execute("SELECT id, status FROM payments").fetchall():
                    if row["id"] not in seen:
                        report.flagged += 1
                        _log(conn, run_at, row["id"], "unknown_to_provider", row["status"], None, "flagged")
                        report.details.append(
                            {"payment_id": row["id"], "issue": "unknown_to_provider",
                             "local": row["status"], "provider": None, "action": "flagged"}
                        )
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare local payments with the provider and repair gaps.")
    parser.add_argument("--provider", choices=["simulated", "razorpay"], default="simulated")
    parser.add_argument("--json", action="store_true", help="print the full report as JSON")
    args = parser.parse_args()

    init_db()
    report = reconcile(get_provider(args.provider))
    if args.json:
        print(json.dumps(asdict(report), indent=2))
        return
    print(f"checked={report.checked} in_sync={report.in_sync} "
          f"fixed={report.fixed} flagged={report.flagged}")
    for d in report.details:
        print(f"  {d['payment_id']}: {d['issue']} (local={d['local']}, provider={d['provider']}) -> {d['action']}")


if __name__ == "__main__":
    main()
