import unittest
from unittest import mock

from app.queries import list_events, list_payments
from app.webhook_service import handle_webhook

from .helpers import DBTestCase, payment_event, signed


class WebhookServiceTests(DBTestCase):
    def test_valid_signed_event_returns_200_and_is_stored(self):
        body, _ = payment_event("payment.captured", "captured")
        result = handle_webhook(body, signed(body), "evt_1")
        self.assertEqual((result.status_code, result.body["status"]), (200, "processed"))
        self.assertEqual(list_payments()[0]["status"], "captured")

    def test_duplicate_returns_200_duplicate(self):
        body, _ = payment_event("payment.captured", "captured")
        handle_webhook(body, signed(body), "evt_1")
        again = handle_webhook(body, signed(body), "evt_1")
        self.assertEqual((again.status_code, again.body["status"]), (200, "duplicate"))

    def test_bad_signature_returns_401_and_stores_nothing(self):
        body, _ = payment_event("payment.captured", "captured")
        result = handle_webhook(body, signed(body, "wrong-secret"), "evt_1")
        self.assertEqual(result.status_code, 401)
        self.assertEqual(list_payments(), [])
        self.assertEqual(list_events(), [])

    def test_missing_signature_returns_401(self):
        body, _ = payment_event("payment.captured", "captured")
        self.assertEqual(handle_webhook(body, None, "evt_1").status_code, 401)

    def test_signed_garbage_returns_400(self):
        body = b"this is not json"
        self.assertEqual(handle_webhook(body, signed(body), "evt_1").status_code, 400)

    def test_signed_json_that_is_not_an_object_returns_400(self):
        body = b"[1,2,3]"
        self.assertEqual(handle_webhook(body, signed(body), "evt_1").status_code, 400)

    def test_malformed_event_returns_400_not_500(self):
        body = b'{"event":"payment.captured"}'
        result = handle_webhook(body, signed(body), "evt_1")
        self.assertEqual(result.status_code, 400)

    def test_transient_failure_returns_500_so_provider_retries(self):
        body, _ = payment_event("payment.captured", "captured")
        with mock.patch("app.ingest.maybe_inject_failure", side_effect=[RuntimeError("db hiccup"), None]):
            first = handle_webhook(body, signed(body), "evt_1")
            retry = handle_webhook(body, signed(body), "evt_1")
        self.assertEqual(first.status_code, 500)
        self.assertEqual(retry.status_code, 200)
        self.assertEqual(len(list_payments()), 1)

    def test_missing_event_id_header_falls_back_to_body_hash(self):
        body, _ = payment_event("payment.captured", "captured")
        handle_webhook(body, signed(body), None)
        again = handle_webhook(body, signed(body), None)
        self.assertEqual(again.body["status"], "duplicate")


if __name__ == "__main__":
    unittest.main()
