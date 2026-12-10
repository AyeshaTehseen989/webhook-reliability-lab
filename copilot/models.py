"""The shapes of data the copilot passes around.

`Report` is the structured answer the investigator must produce. Because it is a
strict Pydantic model, a malformed or out-of-vocabulary answer (for example an
action called "refund_all") is rejected before anything else happens.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, model_validator

RootCause = Literal[
    "no_issue",                   # local and provider agree
    "lost_event",                 # the event that would have fixed it never arrived
    "event_processing_failed",    # it arrived but our server failed to process it
    "event_rejected_malformed",   # it arrived but was unusable, so it was rejected
    "local_ahead_of_provider",    # we are further along than the provider says
    "unknown_to_provider",        # we have a payment the provider has never heard of
    "unexplained_drift",          # data disagree and the events do not explain why
]

Action = Literal["advance_to_provider_status", "escalate_to_human", "no_action"]


class EvidenceItem(BaseModel):
    kind: Literal["event", "fact"]
    ref: str = Field(max_length=120, description="An event_id (kind=event) or a short fact name")
    note: str = Field(default="", max_length=240)


class Report(BaseModel):
    root_cause: RootCause
    summary: str = Field(max_length=500)
    evidence: List[EvidenceItem] = Field(default_factory=list, max_length=10)
    confidence: float = Field(ge=0.0, le=1.0)
    proposed_action: Action
    target_status: Optional[str] = None

    @model_validator(mode="after")
    def _advance_needs_target(self) -> "Report":
        if self.proposed_action == "advance_to_provider_status" and not self.target_status:
            raise ValueError("advance_to_provider_status needs target_status")
        return self


@dataclass
class Facts:
    """Everything known about one payment, gathered with read-only access."""

    payment_id: str
    local: Optional[Dict[str, Any]] = None
    provider: Optional[Dict[str, Any]] = None
    events: List[Dict[str, Any]] = field(default_factory=list)
    history: List[Dict[str, Any]] = field(default_factory=list)

    @property
    def local_status(self) -> Optional[str]:
        return self.local["status"] if self.local else None

    @property
    def provider_status(self) -> Optional[str]:
        return self.provider["status"] if self.provider else None

    @property
    def in_sync(self) -> bool:
        return self.local is not None and self.provider is not None \
            and self.local_status == self.provider_status


@dataclass
class PolicyDecision:
    allowed: bool                 # may the proposed action be offered for approval?
    effective_action: str         # what will actually be offered
    reasons: List[str] = field(default_factory=list)
