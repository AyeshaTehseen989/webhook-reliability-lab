"""The plain rules investigator.

Two jobs: (1) it works with no API key and no network, so the whole product runs
offline; (2) it is the baseline the AI is compared against in the evals. If an AI
investigator cannot beat a page of if-statements, it has not earned its cost.
"""
from __future__ import annotations

from .models import EvidenceItem, Facts, Report


def _ev(event: dict, note: str) -> EvidenceItem:
    return EvidenceItem(kind="event", ref=event["event_id"], note=note)


def diagnose(facts: Facts) -> Report:
    local, prov = facts.local_status, facts.provider_status

    if prov is None:
        return Report(
            root_cause="unknown_to_provider", confidence=0.9,
            summary=f"We have a payment ({local}) that the provider has no record of. "
                    "Do not change it automatically; someone should check where it came from.",
            evidence=[EvidenceItem(kind="fact", ref="provider_has_no_record")],
            proposed_action="escalate_to_human")

    if facts.in_sync:
        return Report(
            root_cause="no_issue", confidence=0.95,
            summary=f"Our record and the provider both say {prov}. Nothing to fix.",
            evidence=[EvidenceItem(kind="fact", ref="statuses_match", note=prov)],
            proposed_action="no_action")

    from app.state import payment_advances

    if local is not None and not payment_advances(local, prov):
        return Report(
            root_cause="local_ahead_of_provider", confidence=0.8,
            summary=f"We say {local} but the provider says {prov}. We are further along than "
                    "the provider, so the provider may be lagging. Re-check later; do not rewind.",
            evidence=[EvidenceItem(kind="fact", ref="local_ahead", note=f"{local} vs {prov}")],
            proposed_action="escalate_to_human")

    announcing = [e for e in facts.events if e["announces_status"] == prov]
    processed = [e for e in announcing if e["handling"] == "processed"]
    failed = [e for e in announcing if e["handling"] == "failed"]
    rejected = [e for e in announcing if e["handling"] == "rejected"]
    advance = dict(proposed_action="advance_to_provider_status", target_status=prov)

    if processed:
        return Report(
            root_cause="unexplained_drift", confidence=0.7,
            summary=f"An event announcing {prov} was processed, yet our record says {local}. "
                    "The events do not explain this; something else changed the record.",
            evidence=[_ev(processed[0], "processed but record still behind")],
            proposed_action="escalate_to_human")
    if failed:
        return Report(
            root_cause="event_processing_failed", confidence=0.9,
            summary=f"The event announcing {prov} reached us but our server failed while processing it "
                    f"({failed[0]['attempts']} attempt{'s' if failed[0]['attempts'] != 1 else ''}). The provider's status is the safe target.",
            evidence=[_ev(failed[0], "failed: " + str(failed[0]["error"])[:120])], **advance)
    if rejected:
        return Report(
            root_cause="event_rejected_malformed", confidence=0.85,
            summary=f"The event announcing {prov} was rejected as malformed, so it never updated our record.",
            evidence=[_ev(rejected[0], "rejected: " + str(rejected[0]["error"])[:120])], **advance)
    return Report(
        root_cause="lost_event", confidence=0.9,
        summary=f"No event announcing {prov} ever reached us, so our record stayed at {local or 'nothing'}. "
                "The event was lost in delivery.",
        evidence=[EvidenceItem(kind="fact", ref="no_event_announcing_" + prov,
                               note=f"{len(facts.events)} event(s) received, none announcing {prov}")],
        **advance)
