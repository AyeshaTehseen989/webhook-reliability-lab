"""Idempotent event ingestion: the heart of the project.

Guarantee: no matter how many times, in what order, or how concurrently the same
event is delivered, its effect is applied at most once, and a failure leaves no
partial changes behind.

How, in one transaction per event:
  1. BEGIN IMMEDIATE            -> take the write lock; concurrent duplicates wait here.
  2. Look up event_id           -> already 'processed'? return "duplicate" (nothing changes).
  3. process_event(...)         -> apply the business change.
  4. Upsert event row 'processed'.
  5. COMMIT.
If anything raises, the whole transaction ROLLS BACK (the payment change disappears
too), a separate small transaction records the failure, and the error propagates so
the endpoint answers 500 and the provider retries later with the SAME event_id.
"""
from __future__ import annotations

import logging
import random
from typing import Any, Dict

from .config import get_settings
from .db import connect, transaction, utcnow
from .handlers import MalformedEventError, process_event

logger = logging.getLogger(__name__)


def maybe_inject_failure() -> None:
    """Demo/test hook: fail AFTER the change was applied but BEFORE commit.

    This is the nastiest real-world failure (crash mid-request). Because the
    change is inside the open transaction, the rollback undoes it, and the
    provider's retry applies it cleanly. Rate defaults to 0 (off).
    """
    rate = get_settings().chaos_server_fail_rate
    if rate > 0 and random.random() < rate:
        raise RuntimeError("chaos: injected failure after applying the event")


def _record_failure(conn, event_id: str, event_type: str, raw: str, status: str, error: str) -> None:
    try:
        with transaction(conn):
            conn.execute(
                "INSERT INTO webhook_events "
                "(event_id, event_type, payload, status, outcome, attempts, error, received_at) "
                "VALUES (?, ?, ?, ?, NULL, 1, ?, ?) "
                "ON CONFLICT(event_id) DO UPDATE SET "
                "status = excluded.status, attempts = webhook_events.attempts + 1, "
                "error = excluded.error "
                "WHERE webhook_events.status != 'processed'",
                (event_id, event_type, raw, status, error[:500], utcnow()),
            )
    except Exception:  # never let bookkeeping hide the original error
        logger.exception("could not record failure for event %s", event_id)


def ingest_event(event_id: str, event_type: str, raw: str, payload: Dict[str, Any]) -> Dict[str, str]:
    """Process one event. Returns {"result": "processed"|"duplicate", "outcome": ...}."""
    with connect() as conn:
        try:
            with transaction(conn):
                row = conn.execute(
                    "SELECT status FROM webhook_events WHERE event_id = ?", (event_id,)
                ).fetchone()
                if row is not None and row["status"] == "processed":
                    return {"result": "duplicate", "outcome": "already_processed"}

                outcome = process_event(conn, event_type, payload)
                maybe_inject_failure()

                now = utcnow()
                conn.execute(
                    "INSERT INTO webhook_events "
                    "(event_id, event_type, payload, status, outcome, attempts, received_at, processed_at) "
                    "VALUES (?, ?, ?, 'processed', ?, 1, ?, ?) "
                    "ON CONFLICT(event_id) DO UPDATE SET "
                    "status = 'processed', outcome = excluded.outcome, "
                    "attempts = webhook_events.attempts + 1, error = NULL, "
                    "processed_at = excluded.processed_at",
                    (event_id, event_type, raw, outcome, now, now),
                )
                return {"result": "processed", "outcome": outcome}
        except MalformedEventError as exc:
            _record_failure(conn, event_id, event_type, raw, "rejected", str(exc))
            raise
        except Exception as exc:
            _record_failure(conn, event_id, event_type, raw, "failed", repr(exc))
            raise
