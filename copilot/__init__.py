"""Payment Incident Copilot: an AI investigator for payment/webhook mismatches.

The one rule of this package: the AI may LOOK and SUGGEST, it may never CHANGE.
Everything that changes data goes through policy.py (checks) and apply.py (a
human-approved, deterministic fix that reuses the lab's own tested code).
"""
