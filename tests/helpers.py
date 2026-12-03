"""Shared test setup: every test gets its own throwaway database file."""
import os
import tempfile
import unittest

from app.db import init_db
from app.signature import compute_signature
from chaos.simulator import build_event_body

SECRET = "test_secret"
ENV_KEYS = ["DB_PATH", "RAZORPAY_WEBHOOK_SECRET", "RAZORPAY_KEY_ID",
            "RAZORPAY_KEY_SECRET", "PROVIDER_STATE_FILE", "CHAOS_SERVER_FAIL_RATE"]


class DBTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._saved_env = {k: os.environ.get(k) for k in ENV_KEYS}
        os.environ["DB_PATH"] = os.path.join(self._tmp.name, "test.db")
        os.environ["PROVIDER_STATE_FILE"] = os.path.join(self._tmp.name, "provider_state.json")
        os.environ["RAZORPAY_WEBHOOK_SECRET"] = SECRET
        os.environ["CHAOS_SERVER_FAIL_RATE"] = "0"
        os.environ.pop("RAZORPAY_KEY_ID", None)
        os.environ.pop("RAZORPAY_KEY_SECRET", None)
        init_db()

    def tearDown(self):
        for key, value in self._saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._tmp.cleanup()


def payment_event(event_type, status, payment_id="pay_1", order_id="order_1", amount=50000):
    """Return (raw_body_bytes, parsed_dict) for a payment event."""
    import json

    body = build_event_body(event_type, payment_id, order_id, amount, status)
    return body, json.loads(body)


def signed(body: bytes, secret: str = SECRET) -> str:
    return compute_signature(secret, body)
