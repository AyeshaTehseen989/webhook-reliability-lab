import threading
import unittest
from unittest import mock

from app.db import connect
from app.handlers import MalformedEventError
from app.ingest import ingest_event
from app.queries import get_order, list_payments

from .helpers import DBTestCase, payment_event


def ingest(event_id, event_type, status, **kw):
    raw, payload = payment_event(event_type, status, **kw)
    return ingest_event(event_id, event_type, raw.decode(), payload)


def event_row(event_id):
    with connect() as conn:
        return dict(conn.execute("SELECT * FROM webhook_events WHERE event_id = ?", (event_id,)).fetchone())


class IngestTests(DBTestCase):
    def test_duplicate_event_is_processed_once(self):
        first = ingest("evt_1", "payment.captured", "captured")
        second = ingest("evt_1", "payment.captured", "captured")
        self.assertEqual(first["result"], "processed")
        self.assertEqual(second["result"], "duplicate")
        self.assertEqual(len(list_payments()), 1)
        self.assertEqual(event_row("evt_1")["attempts"], 1)

    def test_out_of_order_events_never_move_status_backwards(self):
        ingest("evt_2", "payment.captured", "captured")
        late = ingest("evt_1", "payment.authorized", "authorized")  # arrives late
        self.assertEqual(late["outcome"], "ignored_stale")
        self.assertEqual(list_payments()[0]["status"], "captured")
        self.assertEqual(get_order("order_1")["status"], "paid")

    def test_in_order_events_advance_normally(self):
        ingest("evt_1", "payment.authorized", "authorized")
        self.assertEqual(get_order("order_1")["status"], "attempted")
        ingest("evt_2", "payment.captured", "captured")
        self.assertEqual(get_order("order_1")["status"], "paid")

    def test_event_for_unknown_order_creates_placeholder_order(self):
        ingest("evt_1", "payment.captured", "captured", order_id="order_from_elsewhere", amount=12300)
        order = get_order("order_from_elsewhere")
        self.assertEqual(order["status"], "paid")
        self.assertEqual(order["amount"], 12300)

    def test_failure_after_apply_rolls_everything_back_then_retry_succeeds(self):
        with mock.patch("app.ingest.maybe_inject_failure", side_effect=[RuntimeError("boom"), None]):
            with self.assertRaises(RuntimeError):
                ingest("evt_1", "payment.captured", "captured")

            # The payment change was applied inside the transaction, then rolled back.
            self.assertEqual(list_payments(), [])
            self.assertEqual(event_row("evt_1")["status"], "failed")

            # Provider retries with the same event id: this time it sticks.
            retry = ingest("evt_1", "payment.captured", "captured")

        self.assertEqual(retry["result"], "processed")
        self.assertEqual(len(list_payments()), 1)
        row = event_row("evt_1")
        self.assertEqual((row["status"], row["attempts"], row["error"]), ("processed", 2, None))

    def test_malformed_event_is_rejected_and_recorded(self):
        with self.assertRaises(MalformedEventError):
            ingest_event("evt_bad", "payment.captured", "{}", {"event": "payment.captured"})
        self.assertEqual(event_row("evt_bad")["status"], "rejected")
        self.assertEqual(list_payments(), [])

    def test_unsupported_event_is_stored_but_changes_nothing(self):
        result = ingest_event("evt_x", "settlement.processed", "{}", {"event": "settlement.processed"})
        self.assertEqual(result["outcome"], "ignored_unsupported_event")
        self.assertEqual(list_payments(), [])
        self.assertEqual(event_row("evt_x")["status"], "processed")

    def test_concurrent_duplicates_are_processed_exactly_once(self):
        raw, payload = payment_event("payment.captured", "captured")
        results, errors = [], []
        barrier = threading.Barrier(20)

        def worker():
            try:
                barrier.wait()  # release all threads at the same moment
                results.append(ingest_event("evt_race", "payment.captured", raw.decode(), payload)["result"])
            except Exception as exc:  # pragma: no cover - would fail the assertions below
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])
        self.assertEqual(results.count("processed"), 1)
        self.assertEqual(results.count("duplicate"), 19)
        self.assertEqual(event_row("evt_race")["attempts"], 1)


if __name__ == "__main__":
    unittest.main()
