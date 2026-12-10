import { AnimatePresence, motion } from "framer-motion";
import { TOOL_TEXT, summarize } from "./words.js";

// Turn the raw step stream into rows: a lookup shows "Looking…" until its result arrives.
export function toRows(steps) {
  const rows = [];
  for (const s of steps) {
    if (s.type === "tool_call") rows.push({ key: s.i, kind: "tool", name: s.name, pending: true });
    else if (s.type === "tool_result") {
      const row = [...rows].reverse().find((r) => r.kind === "tool" && r.name === s.name && r.pending);
      if (row) Object.assign(row, { pending: false, step: s });
    } else rows.push({ key: s.i, kind: s.type, step: s });
  }
  return rows;
}

export default function Notebook({ steps, running, inv, mode }) {
  const rows = toRows(steps);
  return (
    <aside className="notebook" aria-label="Investigation notebook">
      <header>
        <h2>Investigation notebook</h2>
        <span className="mode">{mode === "llm" ? "AI investigator" : "Rules investigator"}</span>
      </header>
      {!rows.length && !running && <p className="hint pad">Press <kbd>I</kbd> or choose Investigate. Each lookup will appear here as it happens.</p>}
      <ol>
        <AnimatePresence initial={false}>
          {rows.map((r) => (
            <motion.li key={r.key} layout="position" initial={{ opacity: 0, x: 8 }} animate={{ opacity: 1, x: 0 }} transition={{ duration: 0.2 }} className={`row ${r.kind}`}>
              {r.kind === "tool" && (
                <>
                  <span className={`dot ${r.pending ? "pending" : r.step?.is_error ? "bad" : "ok"}`} />
                  <div>
                    <div className="row-title">{TOOL_TEXT[r.name] || r.name}</div>
                    <div className="row-sub">{r.pending ? "Looking…" : summarize(r.step)}</div>
                    {!r.pending && r.step?.output != null && (
                      <details><summary>Raw data · {r.step.ms} ms</summary><pre className="mono">{typeof r.step.output === "string" ? r.step.output : JSON.stringify(r.step.output, null, 2)}</pre></details>
                    )}
                  </div>
                </>
              )}
              {r.kind === "thought" && (<><span className="dot note" /><div className="row-sub">{r.step.text}</div></>)}
              {r.kind === "error" && (<><span className="dot bad" /><div className="row-sub">{r.step.text}</div></>)}
              {r.kind === "report" && (<><span className="dot done" /><div className="row-title">Report written</div></>)}
            </motion.li>
          ))}
        </AnimatePresence>
      </ol>
      {running && <p className="reading">Working<span className="ellipsis" /></p>}
      {inv && !running && (
        <footer>
          <span>{inv.duration_ms} ms</span>
          {inv.mode === "llm" && <span>{(inv.usage.input_tokens + inv.usage.output_tokens).toLocaleString()} tokens</span>}
          {inv.mode === "llm" && <span className="mono">{inv.model}</span>}
        </footer>
      )}
    </aside>
  );
}
