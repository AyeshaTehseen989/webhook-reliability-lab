"""Order creation. Works offline (local ids) or against Razorpay test mode."""
from __future__ import annotations

import uuid
from typing import Any, Dict, Optional

from . import razorpay_client
from .config import get_settings
from .db import connect, transaction, utcnow
from .queries import get_order


def create_order(amount: int, currency: str = "INR", receipt: Optional[str] = None) -> Dict[str, Any]:
    settings = get_settings()
    if settings.razorpay_key_id and settings.razorpay_key_secret:
        order_id = razorpay_client.create_order(amount, currency, receipt)["id"]
    else:
        order_id = "order_" + uuid.uuid4().hex[:14]

    now = utcnow()
    with connect() as conn:
        with transaction(conn):
            # OR IGNORE: a webhook may have created a placeholder row first.
            conn.execute(
                "INSERT OR IGNORE INTO orders (id, amount, currency, status, created_at, updated_at) "
                "VALUES (?, ?, ?, 'created', ?, ?)",
                (order_id, amount, currency, now, now),
            )
    result = get_order(order_id)
    assert result is not None
    return result
