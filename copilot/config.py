"""Copilot settings, read from environment variables on every call (like app/config.py)."""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class CopilotSettings:
    mode: str            # "rules" | "llm"  (what an investigation uses by default)
    model: str           # Anthropic model name used in llm mode
    provider: str        # "simulated" | "razorpay"  (where the provider's truth comes from)
    max_steps: int       # hard cap on agent turns per investigation
    min_confidence: float  # below this the policy refuses to offer an automatic fix
    demo_enabled: bool   # allows POST /copilot/demo/seed (loads fake incidents)
    results_dir: str     # where eval results are written/read


def get_copilot_settings() -> CopilotSettings:
    has_key = bool(os.getenv("ANTHROPIC_API_KEY"))
    requested = os.getenv("COPILOT_MODE", "auto").lower()
    if requested == "auto":
        mode = "llm" if has_key else "rules"
    elif requested in ("rules", "llm"):
        mode = requested
    else:
        raise ValueError("COPILOT_MODE must be auto, rules or llm")
    return CopilotSettings(
        mode=mode,
        model=os.getenv("COPILOT_MODEL", "claude-haiku-5-5"),
        provider=os.getenv("COPILOT_PROVIDER", "simulated"),
        max_steps=int(os.getenv("COPILOT_MAX_STEPS", "8")),
        min_confidence=float(os.getenv("COPILOT_MIN_CONFIDENCE", "0.6")),
        demo_enabled=os.getenv("COPILOT_DEMO", "0") == "1",
        results_dir=os.getenv("COPILOT_RESULTS_DIR", "copilot/evals/results"),
    )
