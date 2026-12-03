"""Webhook signature verification.

Razorpay signs the RAW request body with HMAC-SHA256 using your webhook secret
and sends the hex digest in the X-Razorpay-Signature header. We recompute it and
compare. Two details matter:

1. Sign/verify the exact bytes received. Re-serialising parsed JSON changes
   whitespace/key order and breaks the match.
2. Use hmac.compare_digest, which takes constant time, so an attacker cannot
   learn the signature byte by byte from response timing.
"""
from __future__ import annotations

import hashlib
import hmac
from typing import Optional


def compute_signature(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def verify_signature(secret: str, body: bytes, signature: Optional[str]) -> bool:
    if not signature:
        return False
    return hmac.compare_digest(compute_signature(secret, body), signature)
