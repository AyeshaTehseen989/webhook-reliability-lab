"""FastAPI app: a thin HTTP layer over the framework-independent services.

All the interesting logic lives in webhook_service.py / ingest.py / handlers.py.
"""
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from .db import init_db
from .orders import create_order
from .queries import get_order, list_events, list_payments, list_reconciliation_log
from .webhook_service import handle_webhook
from copilot.api import router as copilot_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(title="Webhook Reliability Lab", lifespan=lifespan)
app.include_router(copilot_router)  # Payment Incident Copilot, see docs/COPILOT.md


class OrderIn(BaseModel):
    amount: int = Field(gt=0, description="Amount in paise (INR minor units), e.g. 50000 = Rs 500")
    currency: str = "INR"
    receipt: Optional[str] = None


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/orders", status_code=201)
def post_order(body: OrderIn):
    try:
        return create_order(body.amount, body.currency, body.receipt)
    except HTTPException:
        raise
    except Exception as exc:  # e.g. Razorpay unreachable / bad keys
        raise HTTPException(status_code=502, detail=f"order creation failed: {exc}")


@app.get("/orders/{order_id}")
def read_order(order_id: str):
    order = get_order(order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="order not found")
    return order


@app.get("/payments")
def read_payments():
    return list_payments()


@app.get("/events")
def read_events(limit: int = 100):
    return list_events(limit)


@app.get("/reconciliation-log")
def read_reconciliation_log(limit: int = 200):
    return list_reconciliation_log(limit)


@app.post("/webhooks/razorpay")
async def razorpay_webhook(
    request: Request,
    x_razorpay_signature: Optional[str] = Header(default=None),
    x_razorpay_event_id: Optional[str] = Header(default=None),
):
    # Read the RAW bytes: the signature is computed over exactly these bytes.
    raw_body = await request.body()
    # The database work is blocking, so run it off the event loop.
    result = await run_in_threadpool(
        handle_webhook, raw_body, x_razorpay_signature, x_razorpay_event_id
    )
    return JSONResponse(status_code=result.status_code, content=result.body)
