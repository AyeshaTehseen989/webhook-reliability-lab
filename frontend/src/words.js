// Plain-language labels. The API speaks in codes; people should not have to.

export const ISSUE_TEXT = {
  missing_locally: "We have no record",
  behind_provider: "Behind Razorpay",
  ahead_of_provider: "Ahead of Razorpay",
  unknown_to_provider: "Razorpay has no record",
  resolved: "Fixed",
};

export const CAUSE_TEXT = {
  no_issue: "Nothing is wrong",
  lost_event: "A message never arrived",
  event_processing_failed: "Our server failed on a message",
  event_rejected_malformed: "A message was unusable",
  local_ahead_of_provider: "We are ahead of Razorpay",
  unknown_to_provider: "Razorpay has never heard of this payment",
  unexplained_drift: "The records disagree and the messages don't explain it",
};

export const STATUS_TEXT = {
  awaiting_approval: "Fix ready",
  needs_human: "Needs a person",
  no_issue: "Nothing wrong",
  applied: "Fixed",
  rejected: "Dismissed",
  stale: "Out of date",
};

export const TOOL_TEXT = {
  get_local_payment: "Our record of the payment",
  get_provider_payment: "What Razorpay says",
  get_events: "Messages we received",
  get_reconciliation_history: "Earlier reconciliation runs",
};

export const money = (paise) =>
  paise == null ? "" : new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 }).format(paise / 100);

export function summarize(step) {
  const out = step.output;
  if (typeof out === "string") return out.slice(0, 140);
  if (out == null) return "Nothing found";
  if (Array.isArray(out)) {
    if (step.name === "get_reconciliation_history") return out.length ? `${out.length} earlier run(s)` : "No earlier runs";
    if (!out.length) return "No messages received";
    return out.map((e) => `${e.announces_status || e.event_type}: ${e.handling}`).join(" · ");
  }
  return out.status ? `Status: ${out.status}` : "Found";
}
