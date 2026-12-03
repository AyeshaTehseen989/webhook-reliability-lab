"""End-to-end: the simulator abuses the system, then we check the final state."""
import os
import random
import unittest

from app.providers import SimulatedProvider
from app.queries import get_order
from app.reconcile import reconcile
from chaos.simulator import ChaosConfig, InProcessTransport, compare_with_truth, run_scenario

from .helpers import SECRET, DBTestCase


class ChaosEndToEndTests(DBTestCase):
    def run_chaos(self, **overrides):
        cfg = ChaosConfig(**overrides)
        transport = InProcessTransport()
        result = run_scenario(transport, SECRET, cfg, os.environ["PROVIDER_STATE_FILE"])
        return transport, result

    def assert_orders_match_truth(self, truth):
        for payment in truth.values():
            expected = "paid" if payment["status"] == "captured" else "attempted"
            self.assertEqual(get_order(payment["order_id"])["status"], expected, payment["id"])

    def test_duplicates_and_reordering_alone_need_no_reconciliation(self):
        # Nothing is dropped, so idempotency + status ranks must be sufficient on their own.
        transport, result = self.run_chaos(orders=40, dup_rate=0.5, drop_rate=0.0,
                                           shuffle=True, forged=5, seed=11)
        self.assertGreater(result.stats["duplicates_sent"], 0)
        self.assertEqual(compare_with_truth(transport, result.truth), [])
        self.assert_orders_match_truth(result.truth)

    def test_forged_events_are_all_rejected(self):
        _, result = self.run_chaos(orders=30, forged=8, seed=5)
        self.assertEqual(result.stats["forged_rejected"], 8)
        self.assertEqual(result.stats["forged_accepted"], 0)

    def test_dropped_events_cause_drift_that_reconciliation_repairs(self):
        transport, result = self.run_chaos(orders=40, dup_rate=0.3, drop_rate=0.2,
                                           shuffle=True, forged=3, seed=7)
        self.assertGreater(result.stats["dropped"], 0)

        before = compare_with_truth(transport, result.truth)
        self.assertGreater(len(before), 0, "scenario should have lost something that matters")

        report = reconcile(SimulatedProvider(os.environ["PROVIDER_STATE_FILE"]))
        self.assertGreater(report.fixed, 0)
        self.assertEqual(report.flagged, 0)
        self.assertEqual(compare_with_truth(transport, result.truth), [])
        self.assert_orders_match_truth(result.truth)

    def test_random_server_failures_are_survived_through_retries(self):
        os.environ["CHAOS_SERVER_FAIL_RATE"] = "0.3"
        random.seed(3)  # makes the injected failures reproducible
        transport, result = self.run_chaos(orders=30, dup_rate=0.3, drop_rate=0.0,
                                           shuffle=True, forged=0, max_retries=25, seed=21)
        self.assertGreater(result.stats["server_errors_seen"], 0)
        self.assertEqual(result.stats["gave_up"], 0)
        self.assertEqual(compare_with_truth(transport, result.truth), [])
        self.assert_orders_match_truth(result.truth)


if __name__ == "__main__":
    unittest.main()
