"""Status ordering: the rule that makes out-of-order delivery safe.

Webhooks are not delivered in order. If "payment.captured" arrives before
"payment.authorized", naively applying events in arrival order would move the
payment BACKWARDS to "authorized". Instead every status has a rank and we only
ever move to a higher rank. Late, lower-ranked events are recorded but ignored.

Simplification (documented in README): ranks are a linear order. Real payment
lifecycles branch a little, but for these five statuses a linear order gives
the right answer in every realistic delivery order.
"""
from __future__ import annotations

from typing import Optional

PAYMENT_RANK = {
    "created": 0,
    "authorized": 1,
    "failed": 2,
    "captured": 3,
    "refunded": 4,
}

ORDER_RANK = {
    "created": 0,
    "attempted": 1,
    "paid": 2,
}

# What a payment status implies for its parent order.
PAYMENT_TO_ORDER_STATUS = {
    "authorized": "attempted",
    "failed": "attempted",
    "captured": "paid",
    "refunded": "paid",
}


def payment_advances(current: Optional[str], new: str) -> bool:
    """True if moving from `current` to `new` is forward progress."""
    if new not in PAYMENT_RANK:
        return False
    if current is None:
        return True
    return PAYMENT_RANK[new] > PAYMENT_RANK.get(current, -1)


def order_advances(current: Optional[str], new: str) -> bool:
    if new not in ORDER_RANK:
        return False
    if current is None:
        return True
    return ORDER_RANK[new] > ORDER_RANK.get(current, -1)
