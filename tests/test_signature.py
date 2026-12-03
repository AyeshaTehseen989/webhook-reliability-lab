import unittest

from app.signature import compute_signature, verify_signature


class SignatureTests(unittest.TestCase):
    body = b'{"event":"payment.captured"}'

    def test_valid_signature_accepted(self):
        self.assertTrue(verify_signature("s3cret", self.body, compute_signature("s3cret", self.body)))

    def test_tampered_body_rejected(self):
        sig = compute_signature("s3cret", self.body)
        self.assertFalse(verify_signature("s3cret", self.body + b" ", sig))

    def test_wrong_secret_rejected(self):
        self.assertFalse(verify_signature("s3cret", self.body, compute_signature("other", self.body)))

    def test_missing_signature_rejected(self):
        self.assertFalse(verify_signature("s3cret", self.body, None))
        self.assertFalse(verify_signature("s3cret", self.body, ""))


if __name__ == "__main__":
    unittest.main()
