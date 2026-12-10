import { motion } from "framer-motion";
import { CAUSE_TEXT } from "./words.js";

export default function Report({ inv, onApprove, onReject, busy, onHover }) {
  const r = inv.report;
  if (!r) {
    return (
      <section className="report">
        <h2>The investigation didn't finish</h2>
        <p>{inv.error || "No report was produced."} A person needs to look at this payment.</p>
        <div className="actions"><button className="btn ghost" onClick={onReject} disabled={busy}>Dismiss</button></div>
      </section>
    );
  }
  const pct = Math.round(r.confidence * 100);
  const blocked = inv.policy && !inv.policy.allowed;
  return (
    <motion.section className="report" initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.25 }}>
      <div className="report-head">
        <h2>{CAUSE_TEXT[r.root_cause]}</h2>
        <span className="confidence" title="How sure the investigator is">
          <span className="bar"><motion.span className="fill" initial={{ width: 0 }} animate={{ width: `${pct}%` }} transition={{ duration: 0.5, ease: "easeOut" }} /></span>
          {pct}% sure
        </span>
      </div>
      <p className="summary">{r.summary}</p>

      {r.evidence.length > 0 && (
        <ul className="evidence">
          {r.evidence.map((e, i) => (
            <li key={i} onMouseEnter={() => e.kind === "event" && onHover(e.ref)} onMouseLeave={() => onHover(null)}>
              <span className="kind">{e.kind === "event" ? "Message" : "Fact"}</span>
              <span>
                {e.kind === "event" && <span className="mono ref">{e.ref}</span>} {e.note || (e.kind === "fact" ? e.ref.replaceAll("_", " ") : "")}
                {inv.ungrounded?.includes(e.ref) && <b className="warn"> (never seen by the investigator)</b>}
              </span>
            </li>
          ))}
        </ul>
      )}

      {blocked && (
        <div className="notice warn-box">
          <strong>The safety check held this back.</strong>
          <ul>{inv.policy.reasons.map((x, i) => <li key={i}>{x}</li>)}</ul>
        </div>
      )}

      {inv.status === "awaiting_approval" && (
        <div className="actions">
          <button className="btn primary" onClick={onApprove} disabled={busy}>
            Set status to {r.target_status} <kbd>A</kbd>
          </button>
          <button className="btn ghost" onClick={onReject} disabled={busy}>Dismiss <kbd>R</kbd></button>
          <span className="hint">Nothing changes until you approve. The fix uses Razorpay's own status.</span>
        </div>
      )}
      {inv.status === "needs_human" && (
        <div className="actions">
          <span className="hint">This one needs a person. The copilot won't change anything.</span>
          <button className="btn ghost" onClick={onReject} disabled={busy}>Dismiss <kbd>R</kbd></button>
        </div>
      )}
      {inv.status === "applied" && <p className="done">Fixed. Status set to {inv.apply_result?.to}, and the change is in the reconciliation log.</p>}
      {inv.status === "rejected" && <p className="hint">Dismissed. Nothing was changed.</p>}
      {inv.status === "stale" && <p className="hint">The records changed after this investigation, so the fix was not applied. Investigate again.</p>}
      {inv.status === "no_issue" && <p className="done">Both records agree. Nothing to fix.</p>}
    </motion.section>
  );
}
