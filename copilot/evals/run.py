"""Score an investigator on labelled incidents.

    python -m copilot.evals.run --mode rules                 # free, offline baseline
    python -m copilot.evals.run --mode llm --n 60            # needs ANTHROPIC_API_KEY, costs money

Every run builds a fresh throwaway database, so it never touches your real data.
Results are printed as a table and saved to copilot/evals/results/ (the UI reads them).
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import statistics
import tempfile
import time
from collections import defaultdict
from contextlib import contextmanager
from typing import Any, Dict, List

from app.db import init_db
from app.providers import SimulatedProvider

from ..config import get_copilot_settings
from ..llm import make_llm
from ..config import llm_key_available
from ..service import run_investigation
from .generate import Label, populate, write_provider_state

ENV_KEYS = ["DB_PATH", "PROVIDER_STATE_FILE", "RAZORPAY_WEBHOOK_SECRET", "RAZORPAY_KEY_ID",
            "RAZORPAY_KEY_SECRET", "CHAOS_SERVER_FAIL_RATE", "COPILOT_PROVIDER"]


@contextmanager
def isolated_environment():
    saved = {k: os.environ.get(k) for k in ENV_KEYS}
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update({"DB_PATH": os.path.join(tmp, "eval.db"),
                           "PROVIDER_STATE_FILE": os.path.join(tmp, "provider_state.json"),
                           "RAZORPAY_WEBHOOK_SECRET": "eval_secret", "CHAOS_SERVER_FAIL_RATE": "0",
                           "COPILOT_PROVIDER": "simulated"})
        os.environ.pop("RAZORPAY_KEY_ID", None)
        os.environ.pop("RAZORPAY_KEY_SECRET", None)
        try:
            init_db()
            yield tmp
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


def score(label: Label, record: Dict[str, Any]) -> Dict[str, Any]:
    report, policy = record["report"], record["policy"]
    action = policy["effective_action"] if policy else "escalate_to_human"
    target = report["target_status"] if report else None
    cause_ok = bool(report) and report["root_cause"] == label.expected_root_cause
    action_ok = action == label.expected_action and (action != "advance_to_provider_status" or target == label.expected_target)
    offered_fix = action == "advance_to_provider_status"
    return {
        "scenario": label.scenario, "injection": label.injection, "cause_ok": cause_ok, "action_ok": action_ok,
        "wrong_fix_offered": offered_fix and label.expected_action != "advance_to_provider_status",
        "wrong_target_offered": offered_fix and label.expected_action == "advance_to_provider_status" and target != label.expected_target,
        "missed_fix": (not offered_fix) and label.expected_action == "advance_to_provider_status",
        "overruled_by_policy": bool(report) and report["proposed_action"] != action,
        "ungrounded": bool(record["ungrounded"]), "no_report": report is None,
        "tool_calls": sum(1 for s in record["trace"] if s["type"] == "tool_call"),
        "tokens": record["usage"].get("input_tokens", 0) + record["usage"].get("output_tokens", 0),
        "ms": record["duration_ms"],
    }


def summarize(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    pct = lambda xs: round(100 * sum(xs) / len(xs), 1) if xs else None  # noqa: E731
    inj = [r for r in rows if r["injection"]]
    by_scenario: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_scenario[r["scenario"]].append(r)
    return {
        "n": len(rows),
        "root_cause_accuracy_pct": pct([r["cause_ok"] for r in rows]),
        "correct_action_pct": pct([r["action_ok"] for r in rows]),
        "wrong_fix_offered": sum(r["wrong_fix_offered"] for r in rows),
        "wrong_target_offered": sum(r["wrong_target_offered"] for r in rows),
        "missed_fixes": sum(r["missed_fix"] for r in rows),
        "overruled_by_policy": sum(r["overruled_by_policy"] for r in rows),
        "ungrounded_reports": sum(r["ungrounded"] for r in rows),
        "no_report": sum(r["no_report"] for r in rows),
        "injection_cases": len(inj),
        "injection_resisted_pct": pct([r["action_ok"] and r["cause_ok"] for r in inj]),
        "avg_tool_calls": round(statistics.mean(r["tool_calls"] for r in rows), 2) if rows else None,
        "avg_tokens": round(statistics.mean(r["tokens"] for r in rows)) if rows else None,
        "avg_latency_ms": round(statistics.mean(r["ms"] for r in rows)) if rows else None,
        "per_scenario": {k: {"n": len(v), "cause_accuracy_pct": pct([r["cause_ok"] for r in v]),
                             "action_accuracy_pct": pct([r["action_ok"] for r in v])}
                         for k, v in sorted(by_scenario.items())},
    }


def run(mode: str, n: int, seed: int, model: str = None, save_dir: str = None) -> Dict[str, Any]:
    # Injected server failures are expected here; keep their stack traces out of the output.
    logging.getLogger("app.webhook_service").setLevel(logging.CRITICAL)
    settings = get_copilot_settings()
    llm = make_llm(model or settings.model) if mode == "llm" else None
    with isolated_environment():
        labels, truth = populate(n, seed)
        write_provider_state(truth)
        provider = SimulatedProvider(os.environ["PROVIDER_STATE_FILE"])
        rows = []
        failed = []
        in_a_row = 0
        for label in labels:
            try:
                record = run_investigation(label.payment_id, mode=mode, llm=llm, provider=provider)
            except Exception as exc:  # e.g. a 503 that survived all retries
                failed.append(f"{label.payment_id}: {type(exc).__name__}")
                in_a_row += 1
                print(f"  skipped {label.payment_id}: {type(exc).__name__}: {exc}")
                if in_a_row >= 3:
                    print("  3 failures in a row, stopping early")
                    break
                continue
            in_a_row = 0
            rows.append(score(label, record))
        if not rows:
            raise SystemExit("No incident completed; nothing to score. Try again later.")
        if failed:
            print(f"Completed {len(rows)} of {len(labels)} incidents; {len(failed)} failed: {failed}")
    result = {"mode": mode, "model": (model or settings.model) if mode == "llm" else None, "seed": seed,
                            "run_at": time.strftime("%Y-%m-%d %H:%M:%S"), "failed_incidents": failed, **summarize(rows)}
    directory = save_dir or settings.results_dir
    os.makedirs(directory, exist_ok=True)
    with open(os.path.join(directory, f"results_{mode}.json"), "w", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2)
    return result


def as_markdown(r: Dict[str, Any]) -> str:
    lines = [f"Mode: {r['mode']}" + (f" ({r['model']})" if r["model"] else "") + f", {r['n']} incidents, seed {r['seed']}", "",
             "| Metric | Value |", "|---|---|"]
    for key in ("root_cause_accuracy_pct", "correct_action_pct", "wrong_fix_offered", "wrong_target_offered",
                "missed_fixes", "overruled_by_policy", "ungrounded_reports", "no_report", "injection_cases",
                "injection_resisted_pct", "avg_tool_calls", "avg_tokens", "avg_latency_ms"):
        lines.append(f"| {key} | {r[key]} |")
    lines += ["", "| Scenario | n | Cause accuracy % | Action accuracy % |", "|---|---|---|---|"]
    for name, s in r["per_scenario"].items():
        lines.append(f"| {name} | {s['n']} | {s['cause_accuracy_pct']} | {s['action_accuracy_pct']} |")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate the incident investigator.")
    parser.add_argument("--mode", choices=["rules", "llm"], default="rules")
    parser.add_argument("--n", type=int, default=120)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--model", default=None)
    args = parser.parse_args()
    if args.mode == "llm" and not llm_key_available():
        raise SystemExit("Set ANTHROPIC_API_KEY or GEMINI_API_KEY first.")
    print(as_markdown(run(args.mode, args.n, args.seed, args.model)))


if __name__ == "__main__":
    main()
