"""Framework-independent webhook handling: bytes in, HTTP status + body out.

Kept separate from FastAPI so it can be unit-tested (and driven by the chaos
simulator) without starting a web server. main.py is a thin wrapper around this.

Order of checks matters:
  1. Verify the signature FIRST, on the raw bytes, before parsing anything.
  2. Parse JSON (400 on garbage).
  3. Ingest (200 processed/duplicate, 400 malformed, 500 for anything transient).

Status codes drive the provider's behaviour: 2xx = "got it, stop retrying";
5xx = "try again later"; 4xx we send only when retrying cannot possibly help.
"""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from typing import Any, Dict, Optional

from .config import get_settings
from .handlers import MalformedEventError
from .ingest import ingest_event
from .signature import verify_signature

logger = logging.getLogger(__name__)


@dataclass
class WebhookResult:
    status_code: int
    body: Dict[str, Any]


def handle_webhook(
    raw_body: bytes, signature: Optional[str], event_id_header: Optional[str]
) -> WebhookResult:
    if not verify_signature(get_settings().webhook_secret, raw_body, signature):
        return WebhookResult(401, {"status": "invalid_signature"})

    try:
        payload = json.loads(raw_body)
        if not isinstance(payload, dict):
            raise ValueError("top-level JSON must be an object")
    except ValueError:
        return WebhookResult(400, {"status": "invalid_json"})

    # Razorpay sends a unique id per event in X-Razorpay-Event-Id. If a sender omits
    # it we fall back to a hash of the body, so identical bodies still dedupe.
    event_id = event_id_header or "body-" + hashlib.sha256(raw_body).hexdigest()
    event_type = str(payload.get("event", ""))

    try:
        result = ingest_event(
            event_id, event_type, raw_body.decode("utf-8", errors="replace"), payload
        )
    except MalformedEventError as exc:
        return WebhookResult(400, {"status": "malformed_event", "detail": str(exc)})
    except Exception:
        logger.exception("webhook processing failed for event %s", event_id)
        return WebhookResult(500, {"status": "error"})

    return WebhookResult(200, {"status": result["result"], "outcome": result["outcome"]})
