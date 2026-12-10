import { AnimatePresence, motion, useReducedMotion } from "framer-motion";

const LABEL = { authorized: "Authorized", captured: "Captured", failed: "Failed", refunded: "Refunded", created: "Created" };

function OurNode({ state, repaired, attempts }) {
  const effective = repaired && state !== "processed" ? "repaired" : state;
  const glyph = { processed: "✓", failed: "×", rejected: "!", missing: "", repaired: "+" }[effective];
  const reduce = useReducedMotion();
  return (
    <span className={`node ours ${effective}`}>
      <AnimatePresence mode="popLayout" initial={false}>
        <motion.span
          key={effective}
          className="node-face"
          initial={reduce ? false : { scale: 0.55, opacity: 0 }}
          animate={{ scale: 1, opacity: 1 }}
          exit={{ opacity: 0, transition: { duration: 0.08 } }}
          transition={{ type: "spring", stiffness: 420, damping: 22 }}
        >
          {glyph}
        </motion.span>
      </AnimatePresence>
      {effective === "failed" && attempts > 1 && <span className="badge">×{attempts}</span>}
    </span>
  );
}

const CAPTION = {
  processed: "Arrived and applied",
  failed: "Arrived, our server failed",
  rejected: "Arrived, unusable",
  missing: "Never arrived",
  repaired: "Set by approved fix",
};

export default function Lanes({ data, repaired, hovered }) {
  const steps = data.steps;
  if (!steps.length) {
    return <p className="hint">Razorpay has no record of this payment, so there is no timeline to compare.</p>;
  }
  const edge = `${50 / steps.length}%`;
  const broken = steps.some((s) => s.state !== "processed") && !repaired;
  return (
    <div className="lanes-wrap">
      <div className="gutter">
        <span className="lane-label one">Razorpay sent</span>
        <span className="lane-label two">We recorded</span>
      </div>
      <div className="lanes" style={{ gridTemplateColumns: `repeat(${steps.length}, 1fr)` }}>
        <span className="rail one" style={{ left: edge, right: edge }} />
        <span className={`rail two ${broken ? "broken" : ""}`} style={{ left: edge, right: edge }} />
        {steps.map((s) => {
          const effective = repaired && s.state !== "processed" ? "repaired" : s.state;
          return (
            <div key={s.status} className={`lane-col ${hovered && hovered === s.event_id ? "hovered" : ""}`}>
              <span className="node theirs" />
              <span className="step-name">{LABEL[s.status] || s.status}</span>
              <span className={`link ${effective}`} />
              <OurNode state={s.state} repaired={repaired} attempts={s.attempts} />
              <span className="caption">{CAPTION[effective]}</span>
              {s.error && effective !== "repaired" && <span className="err mono" title={s.error}>{s.error.slice(0, 44)}</span>}
            </div>
          );
        })}
      </div>
    </div>
  );
}
