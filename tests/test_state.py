import unittest

from app.state import order_advances, payment_advances


class StateTests(unittest.TestCase):
    def test_forward_moves_allowed(self):
        self.assertTrue(payment_advances(None, "authorized"))
        self.assertTrue(payment_advances("authorized", "captured"))
        self.assertTrue(payment_advances("captured", "refunded"))
        self.assertTrue(order_advances("created", "paid"))

    def test_backward_and_sideways_moves_refused(self):
        self.assertFalse(payment_advances("captured", "authorized"))
        self.assertFalse(payment_advances("captured", "captured"))
        self.assertFalse(payment_advances("captured", "failed"))
        self.assertFalse(order_advances("paid", "attempted"))

    def test_unknown_status_never_advances(self):
        self.assertFalse(payment_advances(None, "chargeback_pending"))
        self.assertFalse(order_advances("created", "mystery"))


if __name__ == "__main__":
    unittest.main()
