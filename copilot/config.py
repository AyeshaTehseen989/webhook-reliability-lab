"""Copilot settings, read from environment variables on every call (like app/config.py)."""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class CopilotSettings:
    mode: str            # "rules" | "llm"  (what an investigation uses by default)
    model: str           # model name used in llm mode
    provider: str        # "simulated" | "razorpay"  (where the provider's truth comes from)
    max_steps: int       # hard cap on agent turns per investigation
    min_confidence: float  # below this the policy refuses to offer an automatic fix
    demo_enabled: bool   # allows POST /copilot/demo/seed (loads fake incidents)
    results_dir: str     # where eval results are written/read
    llm_provider: str = "anthropic"  # "anthropic" | "gemini"  (which LLM llm mode calls)


def _pick_llm_provider() -> str:
    requested = os.getenv("COPILOT_LLM", "auto").lower()
    if requested in ("anthropic", "gemini"):
        return requested
    if requested != "auto":
        raise ValueError("COPILOT_LLM must be auto, anthropic or gemini")
    if os.getenv("ANTHROPIC_API_KEY"):
        return "anthropic"
    if os.getenv("GEMINI_API_KEY"):
        return "gemini"
    return "anthropic"


def llm_key_available() -> bool:
    key = "GEMINI_API_KEY" if _pick_llm_provider() == "gemini" else "ANTHROPIC_API_KEY"
    return bool(os.getenv(key))


def get_copilot_settings() -> CopilotSettings:
    llm_provider = _pick_llm_provider()
    has_key = llm_key_available()
    requested = os.getenv("COPILOT_MODE", "auto").lower()
    if requested == "auto":
        mode = "llm" if has_key else "rules"
    elif requested in ("rules", "llm"):
        mode = requested
    else:
        raise ValueError("COPILOT_MODE must be auto, rules or llm")
    default_model = "gemini-4-hydrogen" if llm_provider == "gemini" else "claude-haiku-5-5"
    return CopilotSettings(
        mode=mode,
        model=os.getenv("COPILOT_MODEL", default_model),
        provider=os.getenv("COPILOT_PROVIDER", "simulated"),
        max_steps=int(os.getenv("COPILOT_MAX_STEPS", "8")),
        min_confidence=float(os.getenv("COPILOT_MIN_CONFIDENCE", "0.6")),
        demo_enabled=os.getenv("COPILOT_DEMO", "0") == "1",
        results_dir=os.getenv("COPILOT_RESULTS_DIR", "copilot/evals/results"),
        llm_provider=llm_provider,
    )