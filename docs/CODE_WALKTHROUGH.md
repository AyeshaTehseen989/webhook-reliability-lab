# Code walkthrough: what each file does and why it is written that way

Read in this order. Each section says what the file does, how the solution was arrived at, and what to say if asked about it.

## 1. The problem in one paragraph
A payment provider tells your server about payment events by sending HTTP requests (webhooks). Those requests are **at-least-once** (retried until you answer 2xx, so duplicates happen), **unordered**, and **can be lost**. If your handler just does "update the payment to whatever the event says", you will double-process events, move payments backwards, leave half-finished updates after crashes, and silently drift from reality. Every file below exists to close one of those holes.

## 2. `app/signature.py`: is this request really from the provider?
Anyone can POST to a public URL, so we must verify the sender. The provider computes `HMAC-SHA256(secret, raw_body)` and sends it in a header; we recompute and compare.
- *Why raw bytes?* Parsing JSON and re-serialising changes spacing/key order, so the hash no longer matches. We verify the exact bytes received.
- *Why `hmac.compare_digest`?* Normal `==` stops at the first differing character, leaking timing information. `compare_digest` takes the same time regardless.

## 3. `app/state.py`: the rule that makes reordering harmless
Each status gets a rank (`created 0 < authorized 1 < failed 2 < captured 3 < refunded 4`). `payment_advances(current, new)` is true only if `new` has a higher rank. So if `captured` arrives before `authorized`, the late `authorized` is ignored instead of undoing the capture. **How I arrived at it:** the simplest rule that is order-independent is "state only moves up a ladder"; whichever order events arrive in, the final state is the highest rank seen. (It is a simplification; real lifecycles branch a bit.)

## 4. `app/db.py`: schema + transactions
Four tables: `orders`, `payments`, `webhook_events` (one row per event; `event_id` is the PRIMARY KEY), `reconciliation_log` (audit trail).
`transaction()` runs `BEGIN IMMEDIATE`, then `COMMIT`, or `ROLLBACK` on any exception. `IMMEDIATE` grabs the write lock at the start, so two concurrent requests for the same event cannot both pass the "seen it before?" check: the second waits and then sees the first one's result. We use `isolation_level=None` so Python does not open hidden transactions; we control them explicitly.

## 5. `app/handlers.py`: business rules
`apply_payment_status(...)` inserts or advances a payment (using `state.py`), then rolls the status up to the parent order (`captured -> order paid`). It returns an outcome (`created`, `advanced`, `ignored_stale`, ...) that is stored for visibility. It is used by **both** webhooks and reconciliation, so the two can never disagree about the rules.
`MalformedEventError` marks events that can never succeed (missing fields) so the endpoint can answer 400 instead of 500. A 500 would make the provider retry a broken event forever.
If an event arrives for an order we have not seen, `advance_order` creates a placeholder instead of crashing.

## 6. `app/ingest.py`: the idempotency core
Inside one transaction: check `webhook_events` for this `event_id`; if already `processed` return `duplicate`; otherwise apply the change, record the event as processed, commit. If anything raises, the **whole transaction rolls back** (including the payment change), a second tiny transaction records the failure (`failed`/`rejected`, attempts+1), and the exception propagates so the endpoint returns 500.
`maybe_inject_failure()` raises *after* applying the change but *before* commit on purpose (controlled by `CHAOS_SERVER_FAIL_RATE`). That is the worst-case crash, and the tests show the rollback makes it safe.
**Say in an interview:** "Dedupe key is the provider's event id, enforced by a primary key. The check, the business change, and the event record happen in one transaction, so there is no window where the change is applied but the event is not recorded, or the other way round."

## 7. `app/webhook_service.py` and `app/main.py`
`webhook_service.handle_webhook(bytes, signature, event_id)` is plain Python: verify signature first -> parse JSON -> ingest -> map to status code. It is separate from FastAPI so it can be unit-tested and driven by the simulator without a server. `main.py` just reads the raw body, runs the (blocking) DB work in a threadpool, and returns the result, plus simple order/payment/debug endpoints.

## 8. `app/reconcile.py` + `app/providers.py`: repairing lost events
Ask the provider for every payment's current status and compare with ours: missing -> insert; behind -> advance; equal -> nothing; **ahead or unknown -> flag only**. Flag-only is deliberate: unexplained disagreement should be reviewed by a human, not silently overwritten. Every action is written to `reconciliation_log`. `providers.py` hides *where* the truth comes from (simulator JSON file, or the real Razorpay API), so the job is identical in tests and production.

## 9. `chaos/simulator.py`: proving it works
Plays a hostile provider: creates orders, generates the realistic event sequence per payment (`authorized -> captured`, `failed`, ...), then **drops** some, **duplicates** some, **shuffles** all, adds **forged** ones signed with the wrong secret, and **retries** on 5xx. It records the provider's true final state, then `compare_with_truth()` diffs it against the database. Two transports: `InProcessTransport` (tests) and `HttpTransport` (real server, standard library only).

## 10. `tests/`: what each file proves
`test_ingest` (dedupe, reorder, rollback, 20-thread race), `test_webhook_service` (status codes), `test_reconcile` (each repair case + audit log), `test_chaos_e2e` (duplicates+reordering need no repair; drops need reconciliation; forged all rejected; random server failures survived), `test_api` (HTTP routes, skipped if FastAPI/httpx are missing).

## Questions you should be able to answer
1. Why return 200 for a duplicate instead of an error? *(2xx tells the provider to stop retrying; the event was already handled.)*
2. Why verify the signature before parsing JSON? *(Don't spend work or expose parser behaviour on unauthenticated input.)*
3. What if two copies of one event hit two servers at the same instant? *(Here: SQLite write lock serialises them. On Postgres: unique constraint / row lock.)*
4. Why can't ordering be fixed by timestamps? *(Clocks and retries make them unreliable; ranks make the result independent of arrival order.)*
5. Why is reconciliation needed if webhooks retry? *(Retry windows end, and bugs can acknowledge without saving.)*
6. What would you change for production? *(Postgres, queue-based processing, secrets management, auth/rate limiting on debug endpoints, metrics/alerts on `failed`/`flagged` counts, handle refunds/disputes.)*
