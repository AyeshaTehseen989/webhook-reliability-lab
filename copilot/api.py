"""HTTP API for the copilot. Mounted into the lab's app with two lines in app/main.py."""
from __future__ import annotations

import glob
import json
import os
import queue
import threading
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from app.providers import get_provider

from . import apply as apply_mod
from . import store
from .casefile import case_view
from .config import get_copilot_settings, llm_key_available
from .detect import detect_incidents
from .evals.generate import seed_demo
from .service import run_investigation

router = APIRouter(prefix="/copilot", tags=["copilot"])


class InvestigateIn(BaseModel):
    payment_id: str
    mode: Optional[str] = None  # "rules" | "llm"; default comes from settings


class RejectIn(BaseModel):
    note: str = ""


class SeedIn(BaseModel):
    n: int = 24
    seed: int = 7


def _provider():
    settings = get_copilot_settings()
    try:
        return get_provider(settings.provider)
    except SystemExit as exc:
        raise HTTPException(status_code=502, detail=str(exc))


def _check_mode(mode: Optional[str]) -> None:
    if mode not in (None, "rules", "llm"):
        raise HTTPException(status_code=422, detail="mode must be rules or llm")
    if (mode or get_copilot_settings().mode) == "llm" and not llm_key_available():
        raise HTTPException(status_code=400, detail="llm mode needs ANTHROPIC_API_KEY or GEMINI_API_KEY on the server")


@router.get("/status")
def status():
    s = get_copilot_settings()
    return {"mode": s.mode, "model": s.model if s.mode == "llm" else None, "provider": s.provider,
            "demo_enabled": s.demo_enabled, "llm_available": llm_key_available()}


@router.get("/incidents")
def incidents():
    latest = store.latest_by_payment()
    try:
        found = detect_incidents(_provider())
    except FileNotFoundError:
        # Fresh clone: the simulated provider's state file is only written once the
        # chaos simulator or demo seeding has run. No file means no provider data
        # yet, so there is nothing to investigate.
        return []
    return [{**item, "investigation": latest.get(item["payment_id"])} for item in found]


@router.get("/payments/{payment_id}/case")
def case(payment_id: str):
    try:
        return case_view(payment_id, _provider())
    except FileNotFoundError:
        raise HTTPException(status_code=404,
                            detail="No provider data yet. Load demo incidents first.")


@router.post("/investigations")
async def investigate(body: InvestigateIn):
    _check_mode(body.mode)
    try:
        return await run_in_threadpool(run_investigation, body.payment_id, body.mode)
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.post("/investigations/stream")
async def investigate_stream(body: InvestigateIn):
    """Server-sent events: one `step` event per thing the investigator does, then `done`."""
    _check_mode(body.mode)
    events: "queue.Queue[tuple[str, Any]]" = queue.Queue()

    def worker() -> None:
        try:
            record = run_investigation(body.payment_id, body.mode, on_step=lambda s: events.put(("step", s)))
            events.put(("done", record))
        except Exception as exc:  # report it to the browser instead of hanging the stream
            events.put(("error", {"detail": str(exc)}))

    threading.Thread(target=worker, daemon=True).start()

    async def stream():
        while True:
            kind, data = await run_in_threadpool(events.get)
            yield f"event: {kind}\ndata: {json.dumps(data, default=str)}\n\n"
            if kind in ("done", "error"):
                return

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/investigations")
def list_investigations(limit: int = 50):
    return store.list_recent(limit)


@router.get("/investigations/{investigation_id}")
def read_investigation(investigation_id: str):
    inv = store.get(investigation_id)
    if inv is None:
        raise HTTPException(status_code=404, detail="investigation not found")
    return inv


def _approval_call(fn, *args):
    try:
        return fn(*args)
    except apply_mod.ApprovalError as exc:
        raise HTTPException(status_code=exc.code, detail={"message": exc.message, "reasons": exc.reasons})


@router.post("/investigations/{investigation_id}/approve")
async def approve(investigation_id: str):
    return await run_in_threadpool(_approval_call, apply_mod.approve, investigation_id)


@router.post("/investigations/{investigation_id}/reject")
async def reject(investigation_id: str, body: RejectIn):
    return await run_in_threadpool(_approval_call, apply_mod.reject, investigation_id, body.note)


@router.get("/evals/latest")
def latest_evals() -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for path in glob.glob(os.path.join(get_copilot_settings().results_dir, "results_*.json")):
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        out[data["mode"]] = data
    return out


@router.post("/demo/seed")
async def demo_seed(body: SeedIn):
    if not get_copilot_settings().demo_enabled:
        raise HTTPException(status_code=403, detail="Demo seeding is off. Start the server with COPILOT_DEMO=1.")
    n = max(1, min(body.n, 200))
    labels = await run_in_threadpool(seed_demo, n, body.seed)
    return {"created": len(labels)}
