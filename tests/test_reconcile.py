import json
import os
import unittest

from app.handlers import apply_payment_status
from app.db import connect, transaction
from app.providers import SimulatedProvider
from app.queries import get_order, list_payments, list_reconciliation_log
from app.reconcile import reconcile

from .helpers import DBTestCase


def seed_local(payment_id, status, order_id="order_1", amount=50000):
    with connect() as conn:
        with transaction(conn):
            apply_payment_status(conn, payment_id=payment_id, order_id=order_id, amount=amount,
                                 currency="INR", status=status, source="webhook")


class ReconcileTests(DBTestCase):
    def provider(self, payments):
        path = os.environ["PROVIDER_STATE_FILE"]
        with open(path, "w") as handle:
            json.dump({"payments": payments}, handle)
        return SimulatedProvider(path)

    def p(self, pid, status, order_id="order_1", amount=50000):
        return {"id": pid, "order_id": order_id, "amount": amount, "currency": "INR", "status": status}

    def test_missing_payment_is_inserted_and_order_updated(self):
        report = reconcile(self.provider([self.p("pay_1", "captured")]))
        self.assertEqual((report.fixed, report.flagged), (1, 0))
        self.assertEqual(list_payments()[0]["status"], "captured")
        self.assertEqual(list_payments()[0]["source"], "reconciliation")
        self.assertEqual(get_order("order_1")["status"], "paid")

    def test_payment_behind_provider_is_advanced(self):
        seed_local("pay_1", "authorized")
        report = reconcile(self.provider([self.p("pay_1", "captured")]))
        self.assertEqual(report.fixed, 1)
        self.assertEqual(list_payments()[0]["status"], "captured")

    def test_payment_ahead_of_provider_is_flagged_not_rewound(self):
        seed_local("pay_1", "captured")
        report = reconcile(self.provider([self.p("pay_1", "authorized")]))
        self.assertEqual((report.fixed, report.flagged), (0, 1))
        self.assertEqual(list_payments()[0]["status"], "captured")  # untouched

    def test_local_payment_unknown_to_provider_is_flagged(self):
        seed_local("pay_ghost", "captured", order_id="order_9")
        report = reconcile(self.provider([]))
        self.assertEqual(report.flagged, 1)
        self.assertEqual(report.details[0]["issue"], "unknown_to_provider")

    def test_in_sync_payments_are_left_alone_and_second_run_is_a_noop(self):
        provider = self.provider([self.p("pay_1", "captured")])
        reconcile(provider)
        second = reconcile(provider)
        self.assertEqual((second.in_sync, second.fixed, second.flagged), (1, 0, 0))

    def test_every_change_is_written_to_the_audit_log(self):
        reconcile(self.provider([self.p("pay_1", "captured"), self.p("pay_2", "failed", "order_2")]))
        log = list_reconciliation_log()
        self.assertEqual(sorted(r["payment_id"] for r in log), ["pay_1", "pay_2"])
        self.assertTrue(all(r["issue"] == "missing_locally" and r["action"] == "inserted" for r in log))

    def test_status_the_app_does_not_model_is_flagged_not_stored(self):
        report = reconcile(self.provider([self.p("pay_1", "chargeback_pending")]))
        self.assertEqual((report.fixed, report.flagged), (0, 1))
        self.assertEqual(list_payments(), [])


if __name__ == "__main__":
    unittest.main()
