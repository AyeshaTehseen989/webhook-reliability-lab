"""Settings, read from environment variables on every call.

Reading at call time (instead of once at import) is deliberate: the tests point
DB_PATH at a temporary file per test, and that only works if nothing is cached.
"""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    db_path: str
    webhook_secret: str
    razorpay_key_id: str
    razorpay_key_secret: str
    provider_state_file: str
    chaos_server_fail_rate: float


def get_settings() -> Settings:
    return Settings(
        db_path=os.getenv("DB_PATH", "webhook_lab.db"),
        # The default exists only so the demo runs with zero setup.
        # Set a real secret for anything beyond local experiments.
        webhook_secret=os.getenv("RAZORPAY_WEBHOOK_SECRET", "dev_only_webhook_secret"),
        razorpay_key_id=os.getenv("RAZORPAY_KEY_ID", ""),
        razorpay_key_secret=os.getenv("RAZORPAY_KEY_SECRET", ""),
        provider_state_file=os.getenv("PROVIDER_STATE_FILE", "provider_state.json"),
        chaos_server_fail_rate=float(os.getenv("CHAOS_SERVER_FAIL_RATE", "0") or 0),
    )
