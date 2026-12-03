"""HTTP-level tests through FastAPI's TestClient.

Skipped automatically if fastapi/httpx are not installed. Install them with:
    pip install -r requirements-dev.txt
"""
import unittest

try:
    from fastapi.testclient import TestClient
    from app.main import app
    HAVE_WEB = True
except Exception:  # ImportError, or httpx missing for TestClient
    HAVE_WEB = False

from .helpers import DBTestCase, payment_event, signed


@unittest.skipUnless(HAVE_WEB, "fastapi + httpx not installed")
class ApiTests(DBTestCase):
    def setUp(self):
        super().setUp()
        self.client = TestClient(app)
        self.client.__enter__()  # runs the lifespan (creates tables)

    def tearDown(self):
        self.client.__exit__(None, None, None)
        super().tearDown()

    def test_health(self):
        self.assertEqual(self.client.get("/health").json(), {"status": "ok"})

    def test_create_and_read_order(self):
        created = self.client.post("/orders", json={"amount": 50000})
        self.assertEqual(created.status_code, 201)
        order_id = created.json()["id"]
        self.assertEqual(self.client.get(f"/orders/{order_id}").json()["status"], "created")
        self.assertEqual(self.client.get("/orders/nope").status_code, 404)

    def test_order_amount_must_be_positive(self):
        self.assertEqual(self.client.post("/orders", json={"amount": 0}).status_code, 422)

    def test_webhook_flow_over_http(self):
        order_id = self.client.post("/orders", json={"amount": 50000}).json()["id"]
        body, _ = payment_event("payment.captured", "captured", order_id=order_id)
        headers = {"X-Razorpay-Signature": signed(body), "X-Razorpay-Event-Id": "evt_http_1",
                   "Content-Type": "application/json"}

        first = self.client.post("/webhooks/razorpay", content=body, headers=headers)
        again = self.client.post("/webhooks/razorpay", content=body, headers=headers)
        self.assertEqual((first.status_code, first.json()["status"]), (200, "processed"))
        self.assertEqual((again.status_code, again.json()["status"]), (200, "duplicate"))
        self.assertEqual(self.client.get(f"/orders/{order_id}").json()["status"], "paid")

    def test_webhook_with_bad_signature_is_401(self):
        body, _ = payment_event("payment.captured", "captured")
        response = self.client.post("/webhooks/razorpay", content=body,
                                    headers={"X-Razorpay-Signature": "deadbeef"})
        self.assertEqual(response.status_code, 401)


if __name__ == "__main__":
    unittest.main()
