"""Chaos simulator: plays the part of a misbehaving payment provider.

It creates orders, then generates the webhook events a real provider would send
and deliberately mistreats them:

  * drops some events (they never arrive)             -> reconciliation must repair
  * sends duplicates (same event_id, 1-2 extra times) -> idempotency must absorb
  * shuffles everything (events arrive out of order)  -> status ranks must hold
  * adds forged events signed with the wrong secret   -> signature check must reject
  * retries on 5xx like a real provider does          -> rollback + retry must be safe

It also writes the provider's TRUE final state to a JSON file, so it can compare
the server's database against ground truth before and after reconciliation.

Run against a live server:
    python -m chaos.simulator --orders 30 --drop-rate 0.15 --forged 5
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from app.config import get_settings
from app.signature import compute_signature

EVENT_TYPE = {
    "authorized": "payment.authorized",
    "captured": "payment.captured",
    "failed": "payment.failed",
}
# The events a payment emits on its way to each final status.
SEQUENCES = {
    "captured": ["authorized", "captured"],
    "failed": ["failed"],
    "authorized": ["authorized"],
}


def build_event_body(
    event_type: str,
    payment_id: str,
    order_id: str,
    amount: int,
    status: str,
    created_at: Optional[int] = None,
) -> bytes:
    """A Razorpay-shaped webhook body (the fields this project reads)."""
    envelope = {
        "entity": "event",
        "account_id": "acc_simulated",
        "event": event_type,
        "contains": ["payment"],
        "payload": {
            "payment": {
                "entity": {
                    "id": payment_id,
                    "entity": "payment",
                    "amount": amount,
                    "currency": "INR",
                    "status": status,
                    "order_id": order_id,
                    "method": "upi",
                }
            }
        },
        "created_at": created_at if created_at is not None else int(time.time()),
    }
    return json.dumps(envelope, separators=(",", ":"), sort_keys=True).encode("utf-8")


# --------------------------------------------------------------------------- transports
class InProcessTransport:
    """Calls the services directly (no HTTP). Used by the tests."""

    def create_order(self, amount: int) -> str:
        from app.orders import create_order

        return create_order(amount)["id"]

    def post_webhook(self, body: bytes, signature: str, event_id: str) -> int:
        from app.webhook_service import handle_webhook

        return handle_webhook(body, signature, event_id).status_code

    def list_payments(self) -> List[Dict[str, Any]]:
        from app.queries import list_payments

        return list_payments()


class HttpTransport:
    """Talks to a running server using only the standard library."""

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    def _call(self, method: str, path: str, body: Optional[bytes] = None,
              headers: Optional[Dict[str, str]] = None):
        request = urllib.request.Request(
            self.base_url + path, data=body, method=method, headers=headers or {}
        )
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as exc:  # non-2xx still carries a status code
            return exc.code, exc.read()

    def create_order(self, amount: int) -> str:
        status, data = self._call(
            "POST", "/orders", json.dumps({"amount": amount}).encode(),
            {"Content-Type": "application/json"},
        )
        if status != 201:
            raise RuntimeError(f"POST /orders returned {status}: {data[:200]!r}")
        return json.loads(data)["id"]

    def post_webhook(self, body: bytes, signature: str, event_id: str) -> int:
        status, _ = self._call(
            "POST", "/webhooks/razorpay", body,
            {"Content-Type": "application/json",
             "X-Razorpay-Signature": signature,
             "X-Razorpay-Event-Id": event_id},
        )
        return status

    def list_payments(self) -> List[Dict[str, Any]]:
        status, data = self._call("GET", "/payments")
        if status != 200:
            raise RuntimeError(f"GET /payments returned {status}")
        return json.loads(data)


# --------------------------------------------------------------------------- scenario
@dataclass
class ChaosConfig:
    orders: int = 20
    dup_rate: float = 0.3      # chance an event is delivered again (1-2 extra times)
    drop_rate: float = 0.1     # chance an event is never delivered
    shuffle: bool = True       # deliver in random order
    forged: int = 3            # number of wrongly-signed fake events
    max_retries: int = 8       # attempts per event when the server answers 5xx
    seed: int = 42


@dataclass
class Delivery:
    event_id: str
    body: bytes
    signature: str
    expect_rejected: bool = False


@dataclass
class ScenarioResult:
    truth: Dict[str, Dict[str, Any]]
    stats: Dict[str, int] = field(default_factory=dict)


def run_scenario(transport, secret: str, cfg: ChaosConfig,
                 state_file: Optional[str] = None) -> ScenarioResult:
    rng = random.Random(cfg.seed)
    truth: Dict[str, Dict[str, Any]] = {}
    events: List[Delivery] = []
    counter = 0

    for i in range(cfg.orders):
        amount = rng.randrange(100, 5000) * 100
        order_id = transport.create_order(amount)
        payment_id = f"pay_s{cfg.seed}_{i:04d}"
        final = rng.choices(["captured", "failed", "authorized"], weights=[70, 15, 15])[0]
        truth[payment_id] = {
            "id": payment_id, "order_id": order_id, "amount": amount,
            "currency": "INR", "status": final,
        }
        for status in SEQUENCES[final]:
            counter += 1
            body = build_event_body(EVENT_TYPE[status], payment_id, order_id, amount, status)
            events.append(Delivery(f"evt_s{cfg.seed}_{counter:05d}", body,
                                   compute_signature(secret, body)))

    stats = {"events_generated": len(events), "dropped": 0, "duplicates_sent": 0,
             "forged_sent": cfg.forged, "forged_rejected": 0, "forged_accepted": 0,
             "delivered_ok": 0, "server_errors_seen": 0, "gave_up": 0}

    deliveries: List[Delivery] = []
    for ev in events:
        if rng.random() < cfg.drop_rate:
            stats["dropped"] += 1
            continue
        deliveries.append(ev)
        if rng.random() < cfg.dup_rate:
            for _ in range(rng.randint(1, 2)):
                deliveries.append(ev)
                stats["duplicates_sent"] += 1

    victims = list(truth.values())
    for k in range(cfg.forged):
        victim = rng.choice(victims)
        body = build_event_body("payment.captured", victim["id"], victim["order_id"],
                                victim["amount"], "captured")
        deliveries.append(Delivery(f"evt_forged_s{cfg.seed}_{k}", body,
                                   compute_signature("attacker-guess", body),
                                   expect_rejected=True))

    if cfg.shuffle:
        rng.shuffle(deliveries)

    for d in deliveries:
        status = 0
        for _attempt in range(cfg.max_retries):
            status = transport.post_webhook(d.body, d.signature, d.event_id)
            if status < 500:
                break
            stats["server_errors_seen"] += 1
        else:
            stats["gave_up"] += 1  # every attempt returned 5xx

        if d.expect_rejected:
            stats["forged_rejected" if status == 401 else "forged_accepted"] += 1
        elif status == 200:
            stats["delivered_ok"] += 1

    if state_file:
        with open(state_file, "w", encoding="utf-8") as handle:
            json.dump({"payments": list(truth.values())}, handle, indent=2)

    return ScenarioResult(truth=truth, stats=stats)


def compare_with_truth(transport, truth: Dict[str, Dict[str, Any]]) -> List[str]:
    """Differences between the server's payments and the provider's ground truth."""
    local = {p["id"]: p for p in transport.list_payments()}
    problems: List[str] = []
    for payment_id, expected in truth.items():
        got = local.get(payment_id)
        if got is None:
            problems.append(f"{payment_id}: missing (provider says {expected['status']})")
        elif got["status"] != expected["status"]:
            problems.append(
                f"{payment_id}: local={got['status']} provider={expected['status']}"
            )
    return problems


# --------------------------------------------------------------------------- CLI
def main() -> None:
    parser = argparse.ArgumentParser(description="Chaos simulator for the webhook lab.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--orders", type=int, default=20)
    parser.add_argument("--dup-rate", type=float, default=0.3)
    parser.add_argument("--drop-rate", type=float, default=0.1)
    parser.add_argument("--no-shuffle", action="store_true")
    parser.add_argument("--forged", type=int, default=3)
    parser.add_argument("--max-retries", type=int, default=8)
    parser.add_argument("--seed", type=int, default=42,
                        help="change this to run the scenario again with fresh ids")
    parser.add_argument("--state-file", default=get_settings().provider_state_file)
    parser.add_argument("--verify-only", action="store_true",
                        help="skip the run; just compare the server with the saved ground truth")
    args = parser.parse_args()

    transport = HttpTransport(args.base_url)

    try:
        if args.verify_only:
            with open(args.state_file, "r", encoding="utf-8") as handle:
                truth = {p["id"]: p for p in json.load(handle)["payments"]}
        else:
            cfg = ChaosConfig(
                orders=args.orders, dup_rate=args.dup_rate, drop_rate=args.drop_rate,
                shuffle=not args.no_shuffle, forged=args.forged,
                max_retries=args.max_retries, seed=args.seed,
            )
            result = run_scenario(transport, get_settings().webhook_secret, cfg, args.state_file)
            truth = result.truth
            print("Delivery stats:")
            for key, value in result.stats.items():
                print(f"  {key:20} {value}")
        problems = compare_with_truth(transport, truth)
    except urllib.error.URLError as exc:
        sys.exit(f"Could not reach {args.base_url} ({exc.reason}). Is the server running?")

    print(f"\nMismatches vs provider truth: {len(problems)}")
    for line in problems[:20]:
        print("  " + line)
    if len(problems) > 20:
        print(f"  ... and {len(problems) - 20} more")
    if problems:
        print("\nRun: python -m app.reconcile --provider simulated   (then --verify-only again)")


if __name__ == "__main__":
    main()
