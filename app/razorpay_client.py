"""Minimal Razorpay REST client (standard library only).

Used only when RAZORPAY_KEY_ID / RAZORPAY_KEY_SECRET are set (use TEST-mode keys).
Everything else in the project runs offline against the simulator.

NOTE: this module is NOT exercised by the automated tests (they have no network).
Check request/response shapes against the current Razorpay API docs before relying
on it: https://razorpay.com/docs/api/
"""
from __future__ import annotations

import base64
import json
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

from .config import get_settings

API_BASE = "https://api.razorpay.com/v1"


def _request(
    method: str,
    path: str,
    body: Optional[Dict[str, Any]] = None,
    params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    settings = get_settings()
    token = base64.b64encode(
        f"{settings.razorpay_key_id}:{settings.razorpay_key_secret}".encode()
    ).decode()
    url = API_BASE + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"Authorization": f"Basic {token}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.loads(response.read())


def create_order(amount: int, currency: str, receipt: Optional[str]) -> Dict[str, Any]:
    payload: Dict[str, Any] = {"amount": amount, "currency": currency}
    if receipt:
        payload["receipt"] = receipt
    return _request("POST", "/orders", body=payload)


def fetch_all_payments(page_size: int = 100, max_pages: int = 50) -> List[Dict[str, Any]]:
    """List payments page by page and normalise to the shape the reconciler expects."""
    items: List[Dict[str, Any]] = []
    skip = 0
    for _ in range(max_pages):
        page = _request("GET", "/payments", params={"count": page_size, "skip": skip})
        batch = page.get("items", [])
        items.extend(batch)
        if len(batch) < page_size:
            break
        skip += page_size
    return [
        {
            "id": p["id"],
            "order_id": p.get("order_id"),
            "amount": p["amount"],
            "currency": p.get("currency", "INR"),
            "status": p["status"],
        }
        for p in items
    ]
