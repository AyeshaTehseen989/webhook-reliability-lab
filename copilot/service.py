"""Run one investigation end to end: gather, diagnose, check policy, save."""
from __future__ import annotations

import time
import uuid
from typing import Any, Callable, Dict, List, Optional

from app.db import utcnow
from app.providers import get_provider

from . import store
from .agent import run_agent
from .baseline import diagnose
from .config import get_copilot_settings
from .llm import AnthropicLLM
from .models import PolicyDecision, Report
from .policy import check
from .tools import TOOL_DEFINITIONS, ReadOnlyTools


def _provider(settings):
    try:
        return get_provider(settings.provider)
    except SystemExit as exc:  # app.providers exits on bad config; an API should not exit
        raise RuntimeError(str(exc)) from exc


def run_investigation(payment_id: str, mode: Optional[str] = None, llm: Any = None, provider: Any = None,
                      on_step: Optional[Callable[[Dict[str, Any]], None]] = None) -> Dict[str, Any]:
    settings = get_copilot_settings()
    mode = mode or settings.mode
    if mode not in ("rules", "llm"):
        raise ValueError("mode must be rules or llm")
    provider = provider or _provider(settings)
    began = time.perf_counter()

    trace: List[Dict[str, Any]] = []
    tools = ReadOnlyTools(payment_id, provider)
    report: Optional[Report] = None
    error: Optional[str] = None
    usage: Dict[str, int] = {"input_tokens": 0, "output_tokens": 0, "turns": 0}

    if mode == "rules":
        def emit(step):
            step["i"] = len(trace)
            step["t_ms"] = int((time.perf_counter() - began) * 1000)
            trace.append(step)
            if on_step:
                on_step(step)

        for tool in TOOL_DEFINITIONS:
            emit({"type": "tool_call", "name": tool["name"]})
            t0 = time.perf_counter()
            output = tools.run(tool["name"])
            emit({"type": "tool_result", "name": tool["name"], "output": output,
                  "ms": int((time.perf_counter() - t0) * 1000), "is_error": False})
        report = diagnose(tools.gather_facts())
        emit({"type": "report", "name": "rules"})
        model = None
    else:
        llm = llm or AnthropicLLM(settings.model)
        outcome = run_agent(payment_id, tools, llm, settings.max_steps, on_step)
        report, trace, usage, error = outcome.report, outcome.trace, outcome.usage, outcome.error
        model = getattr(llm, "model", settings.model)

    # Policy runs on facts WE fetch with a fresh tool set. Nothing the model said is trusted,
    # and the "seen events" used for the grounding check come only from the model's own lookups.
    facts = ReadOnlyTools(payment_id, provider).gather_facts()
    policy: Optional[PolicyDecision] = None
    ungrounded: List[str] = []
    if report is not None:
        seen = tools.seen_event_ids if mode == "llm" else {e["event_id"] for e in facts.events}
        ungrounded = [e.ref for e in report.evidence if e.kind == "event" and e.ref not in seen]
        policy = check(report, facts, seen, settings.min_confidence)

    if report is None:
        status = "needs_human"
    elif policy.allowed and policy.effective_action == "advance_to_provider_status":
        status = "awaiting_approval"
    elif policy.allowed and policy.effective_action == "no_action":
        status = "no_issue"
    else:
        status = "needs_human"

    record = {
        "id": uuid.uuid4().hex[:12], "payment_id": payment_id, "created_at": utcnow(),
        "mode": mode, "model": model, "status": status,
        "report": report.model_dump() if report else None,
        "policy": {"allowed": policy.allowed, "effective_action": policy.effective_action,
                   "reasons": policy.reasons} if policy else None,
        "trace": trace, "usage": usage, "error": error,
        "duration_ms": int((time.perf_counter() - began) * 1000), "ungrounded": ungrounded,
        "decided_at": None, "decision_note": None, "apply_result": None,
    }
    store.save(record)
    return record
