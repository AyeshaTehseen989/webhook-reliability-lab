import { motion } from "framer-motion";
import { ISSUE_TEXT, STATUS_TEXT, money } from "./words.js";

export default function IncidentList({ incidents, selectedId, onSelect, canSeed, onSeed, seeding }) {
  if (!incidents.length) {
    return (
      <div className="empty">
        <h2>Everything matches</h2>
        <p>Your records agree with Razorpay's, so there is nothing to investigate.</p>
        {canSeed && (
          <button className="btn" onClick={onSeed} disabled={seeding}>
            {seeding ? "Loading…" : "Load demo incidents"}
          </button>
        )}
        {!canSeed && <p className="hint">To try the copilot with fake incidents, start the API with <code>COPILOT_DEMO=1</code>.</p>}
      </div>
    );
  }
  return (
    <ul className="incidents" role="listbox" aria-label="Incidents">
      {incidents.map((i) => {
        const state = i.resolved ? "applied" : i.investigation?.status;
        const active = i.payment_id === selectedId;
        return (
          <li key={i.payment_id}>
            <button className={`incident ${active ? "active" : ""}`} role="option" aria-selected={active} onClick={() => onSelect(i.payment_id)}>
              {active && <motion.span layoutId="incident-marker" className="marker" transition={{ type: "spring", stiffness: 500, damping: 40 }} />}
              <span className="incident-top">
                <span className="mono id">{i.payment_id}</span>
                <span className="amount">{money(i.amount)}</span>
              </span>
              <span className="incident-bottom">
                <span>{ISSUE_TEXT[i.resolved ? "resolved" : i.issue]}</span>
                {state && <span className={`pill ${state}`}>{STATUS_TEXT[state]}</span>}
              </span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}
