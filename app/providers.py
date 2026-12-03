"""Where the reconciliation job gets the provider's version of the truth.

Two interchangeable sources, both returning dicts shaped like
{"id", "order_id", "amount", "currency", "status"}:

  * SimulatedProvider: reads a JSON file written by the chaos simulator, so you
    can demo "events were lost, reconciliation repairs them" fully offline.
  * RazorpayProvider: lists payments from the real Razorpay API (test mode).
"""
from __future__ import annotations

import json
from typing import Any, Dict, List

from . import razorpay_client
from .config import get_settings


class SimulatedProvider:
    def __init__(self, path: str):
        self.path = path

    def list_payments(self) -> List[Dict[str, Any]]:
        with open(self.path, "r", encoding="utf-8") as handle:
            return list(json.load(handle)["payments"])


class RazorpayProvider:
    def list_payments(self) -> List[Dict[str, Any]]:
        return razorpay_client.fetch_all_payments()


def get_provider(name: str):
    if name == "simulated":
        return SimulatedProvider(get_settings().provider_state_file)
    if name == "razorpay":
        settings = get_settings()
        if not (settings.razorpay_key_id and settings.razorpay_key_secret):
            raise SystemExit("Set RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET (test mode) first.")
        return RazorpayProvider()
    raise SystemExit(f"unknown provider: {name}")
