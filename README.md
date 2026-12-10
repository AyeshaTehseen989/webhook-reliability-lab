# Webhook Reliability Lab

A small payments backend (FastAPI + SQLite) built around one question:
**what happens when a payment provider's webhooks are duplicated, reordered, lost, forged, or your server fails halfway through?**

It receives Razorpay-style webhooks and stays correct under all of those, then proves it with a chaos simulator and an automated test suite.

| Real-world problem | What the provider does | How this project handles it | Proven by |
|---|---|---|---|
| **Duplicates** | Retries until it sees a 2xx, so the same event can arrive many times | `event_id` is a primary key; each event is applied once, even under concurrent delivery | `test_duplicate_event_is_processed_once`, `test_concurrent_duplicates_are_processed_exactly_once` |
| **Out-of-order** | No ordering guarantee | Statuses have ranks; a payment only moves forward, never back | `test_out_of_order_events_never_move_status_backwards` |
| **Crash mid-request** | Sees a 5xx, retries later | Change + bookkeeping are one transaction; failure rolls everything back, retry applies it cleanly | `test_failure_after_apply_rolls_everything_back_then_retry_succeeds` |
| **Lost events** | Gives up after its retry window | Reconciliation job compares with the provider and repairs gaps, with an audit log | `test_dropped_events_cause_drift_that_reconciliation_repairs` |
| **Forged requests** | n/a (an attacker) | HMAC-SHA256 over the raw body, constant-time compare, checked before parsing | `test_forged_events_are_all_rejected` |
| **Permanently broken events** | Retries a 5xx forever | Malformed events get 400 (no retry loop) and are recorded as `rejected` | `test_malformed_event_returns_400_not_500` |

## Architecture

```
 Provider / chaos simulator
        |  POST /webhooks/razorpay  (raw body + X-Razorpay-Signature + X-Razorpay-Event-Id)
        v
 app/main.py            thin FastAPI layer
        v
 app/webhook_service.py verify signature -> parse JSON -> map result to HTTP status
        v
 app/ingest.py          ONE transaction: dedupe check -> apply -> record event -> commit
        v
 app/handlers.py        business rules (status ranks, order roll-up)   <-- also used by reconcile
        v
 SQLite: orders, payments, webhook_events, reconciliation_log

 app/reconcile.py  --asks-->  app/providers.py (simulated file, or real Razorpay API)
```

HTTP status codes are the contract with the provider: **200** = stop retrying (processed *or* duplicate), **401** = bad signature, **400** = permanently unusable event, **500** = try again.

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
python -m pytest -q                                      # run the tests first
```

Run the server (terminal 1):
```bash
export RAZORPAY_WEBHOOK_SECRET=demo_secret               # Windows PowerShell: $env:RAZORPAY_WEBHOOK_SECRET="demo_secret"
uvicorn app.main:app --reload
# interactive docs: http://127.0.0.1:8000/docs
```

Abuse it (terminal 2, same secret exported):
```bash
python -m chaos.simulator --orders 30 --drop-rate 0.15 --dup-rate 0.4 --forged 5
```
You'll see delivery stats and a list of payments whose status differs from the provider's truth (caused by dropped events). Then repair and re-check:
```bash
python -m app.reconcile --provider simulated
python -m chaos.simulator --verify-only                  # expect: Mismatches vs provider truth: 0
```
Look inside: `GET /events`, `GET /payments`, `GET /reconciliation-log`.

To re-run the scenario against the same database, change `--seed` (it controls the generated ids).

### Demo of the rollback guarantee
Start the server with `CHAOS_SERVER_FAIL_RATE=0.3`. 30% of webhooks now fail *after* being applied but *before* commit. The simulator retries like a real provider and the final state is still correct.

### Using real Razorpay (optional, test mode only)
Put **test-mode** keys in `RAZORPAY_KEY_ID` / `RAZORPAY_KEY_SECRET`, set the Dashboard webhook secret as `RAZORPAY_WEBHOOK_SECRET`, expose the server with a tunnel (ngrok / cloudflared), and point the webhook URL at `/webhooks/razorpay`. `POST /orders` then creates real test orders and `python -m app.reconcile --provider razorpay` reconciles against the real API.
`app/razorpay_client.py` is **not covered by automated tests** (no network in CI); check it against Razorpay's current API docs before relying on it.

## Tests

`python -m pytest -q` (or `python -m unittest discover -s tests -t .`). Covers signatures, state ranks, ingestion (including a 20-thread race on one event), HTTP status mapping, reconciliation, four end-to-end chaos scenarios, and API routes via FastAPI's TestClient. CI runs on every push (`.github/workflows/ci.yml`).

## Design decisions and honest limitations

- **SQLite, one writer at a time.** `BEGIN IMMEDIATE` makes concurrent duplicates queue up, which is what makes the dedupe check race-free. On PostgreSQL you would use `INSERT ... ON CONFLICT DO NOTHING` plus a row lock (`SELECT ... FOR UPDATE`) or a unique-constraint-first claim, and a real connection pool.
- **Linear status ranks** (`created < authorized < failed < captured < refunded`). Real lifecycles branch slightly; this order is correct for the realistic delivery orders of these statuses but is a simplification.
- **Only three payment events + `order.paid` are handled.** Refunds, disputes and settlements are stored and ignored (`ignored_unsupported_event`). Adding one means a new branch in `handlers.process_event` plus tests.
- **Processing is synchronous inside the request.** At scale you would acknowledge fast and process from a queue (the `webhook_events` table is already shaped for that).
- **No auth on the GET/debug endpoints and no rate limiting.** Fine for a lab, not for production.
- **Default webhook secret is a placeholder** so the demo runs with zero setup. Always set your own.
- **Reconciliation never rewinds data.** If local is ahead of the provider, or a payment is unknown to the provider, it is flagged for a human, not overwritten.

## Project layout

```
app/        main.py, webhook_service.py, ingest.py, handlers.py, state.py, signature.py,
            reconcile.py, providers.py, orders.py, queries.py, razorpay_client.py, db.py, config.py
chaos/      simulator.py     (the misbehaving provider + ground-truth comparison)
tests/      unit, integration and end-to-end tests
docs/       CODE_WALKTHROUGH.md   (how each part works and why; read before interviews)
```

## Payment Incident Copilot (AI investigator)

An AI agent that investigates payments whose records disagree with the provider, explains why with evidence, and
proposes a fix that a human approves. It can only read; every change goes through a policy check and the lab's own
tested code. Includes a React UI, an eval harness with a rules baseline, and prompt-injection tests.
See [docs/COPILOT.md](docs/COPILOT.md).
