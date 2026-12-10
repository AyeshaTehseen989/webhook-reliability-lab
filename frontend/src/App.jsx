import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import * as api from "./api.js";
import IncidentList from "./IncidentList.jsx";
import Lanes from "./Lanes.jsx";
import Notebook from "./Notebook.jsx";
import Report from "./Report.jsx";
import Scoreboard from "./Scoreboard.jsx";
import { ISSUE_TEXT, money } from "./words.js";

export default function App() {
  const [status, setStatus] = useState(null);
  const [incidents, setIncidents] = useState([]);
  const [resolved, setResolved] = useState({});            // payment_id -> amount, fixed this session
  const [selectedId, setSelectedId] = useState(null);
  const [caseData, setCaseData] = useState(null);
  const [inv, setInv] = useState(null);
  const [steps, setSteps] = useState([]);
  const [running, setRunning] = useState(false);
  const [busy, setBusy] = useState(false);
  const [mode, setMode] = useState("rules");
  const [evals, setEvals] = useState({});
  const [showScore, setShowScore] = useState(false);
  const [seeding, setSeeding] = useState(false);
  const [hovered, setHovered] = useState(null);
  const [error, setError] = useState(null);
  const [loaded, setLoaded] = useState(false);
  const runId = useRef(0);

  const list = useMemo(() => {
    const live = new Set(incidents.map((i) => i.payment_id));
    const pinned = Object.entries(resolved).filter(([id]) => !live.has(id)).map(([payment_id, amount]) => ({ payment_id, amount, resolved: true }));
    return [...pinned, ...incidents];
  }, [incidents, resolved]);

  const refreshIncidents = useCallback(async () => {
    const data = await api.getIncidents();
    setIncidents(data);
    return data;
  }, []);

  const boot = useCallback(async () => {
    try {
      setError(null);
      const [s, data, e] = await Promise.all([api.getStatus(), api.getIncidents(), api.getEvals()]);
      setStatus(s); setEvals(e); setIncidents(data); setMode(s.mode);
      setSelectedId((cur) => cur || data[0]?.payment_id || null);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoaded(true);
    }
  }, []);
  useEffect(() => { boot(); }, [boot]);

  // Load the case file and any saved investigation when the selection changes.
  useEffect(() => {
    if (!selectedId) { setCaseData(null); setInv(null); setSteps([]); return; }
    let cancelled = false;
    setInv(null); setSteps([]);
    api.getCase(selectedId).then((c) => !cancelled && setCaseData(c)).catch((e) => setError(e.message));
    const saved = incidents.find((i) => i.payment_id === selectedId)?.investigation;
    if (saved) api.getInvestigation(saved.id).then((r) => { if (!cancelled) { setInv(r); setSteps(r.trace); } }).catch(() => {});
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedId]);

  const investigate = useCallback(async () => {
    if (!selectedId || running) return;
    const mine = ++runId.current;
    setRunning(true); setInv(null); setSteps([]); setError(null);
    try {
      const record = await api.investigate(selectedId, mode, (s) => runId.current === mine && setSteps((cur) => [...cur, s]));
      if (runId.current !== mine) return;
      setInv(record); setSteps(record.trace);
      await refreshIncidents();
    } catch (e) {
      setError(e.message);
    } finally {
      if (runId.current === mine) setRunning(false);
    }
  }, [selectedId, running, mode, refreshIncidents]);

  const decide = useCallback(async (kind) => {
    if (!inv || busy) return;
    setBusy(true); setError(null);
    try {
      const next = kind === "approve" ? await api.approve(inv.id) : await api.reject(inv.id);
      setInv(next);
      if (kind === "approve") {
        setResolved((r) => ({ ...r, [selectedId]: caseData?.provider?.amount }));
        setCaseData(await api.getCase(selectedId));
      }
      await refreshIncidents();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }, [inv, busy, selectedId, caseData, refreshIncidents]);

  const seed = async () => {
    setSeeding(true);
    try { await api.seedDemo(); const data = await refreshIncidents(); setSelectedId((cur) => cur || data[0]?.payment_id || null); }
    catch (e) { setError(e.message); }
    finally { setSeeding(false); }
  };

  // Keyboard: J/K move, I investigate, A approve, R dismiss.
  useEffect(() => {
    const onKey = (e) => {
      if (e.metaKey || e.ctrlKey || e.altKey || /input|textarea|select/i.test(e.target.tagName)) return;
      const k = e.key.toLowerCase();
      const idx = list.findIndex((i) => i.payment_id === selectedId);
      if (k === "j" && list[idx + 1]) setSelectedId(list[idx + 1].payment_id);
      else if (k === "k" && list[idx - 1]) setSelectedId(list[idx - 1].payment_id);
      else if (k === "i") investigate();
      else if (k === "a" && inv?.status === "awaiting_approval") decide("approve");
      else if (k === "r" && inv && ["awaiting_approval", "needs_human"].includes(inv.status)) decide("reject");
      else if (k === "escape") setShowScore(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [list, selectedId, investigate, decide, inv]);

  const selected = list.find((i) => i.payment_id === selectedId);
  const repaired = inv?.status === "applied";
  const open = incidents.length;

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand"><span className="mark"><i /><i /></span>Incident Copilot</div>
        <div className="top-actions">
          <div className="seg" role="group" aria-label="Investigator">
            <button className={mode === "rules" ? "on" : ""} onClick={() => setMode("rules")}>Rules</button>
            <button className={mode === "llm" ? "on" : ""} onClick={() => setMode("llm")} disabled={!status?.llm_available} title={status?.llm_available ? "" : "Set ANTHROPIC_API_KEY on the server to enable"}>AI</button>
          </div>
          <button className="btn ghost" onClick={() => setShowScore(true)}>Scoreboard</button>
        </div>
      </header>

      {error && <div className="banner" role="alert">{error}<button onClick={() => setError(null)} aria-label="Dismiss">×</button></div>}

      <main className="grid">
        <nav className="col list">
          <h2>Incidents <span className="count">{open}</span></h2>
          {loaded && <IncidentList incidents={list} selectedId={selectedId} onSelect={setSelectedId} canSeed={status?.demo_enabled} onSeed={seed} seeding={seeding} />}
        </nav>

        <section className="col case">
          {!selected && loaded && !error && <div className="empty"><h2>Select an incident</h2><p>Use <kbd>J</kbd> and <kbd>K</kbd> to move through the list.</p></div>}
          {selected && caseData && (
            <>
              <header className="case-head">
                <div>
                  <h1 className="mono">{selected.payment_id}</h1>
                  <p>{money(caseData.provider?.amount ?? caseData.local?.amount)} · {ISSUE_TEXT[selected.resolved ? "resolved" : selected.issue]}</p>
                </div>
                <div className="chips">
                  <span className="chip">We say
                    <AnimatePresence mode="popLayout" initial={false}>
                      <motion.b key={caseData.local?.status || "none"} initial={{ y: 8, opacity: 0 }} animate={{ y: 0, opacity: 1 }} exit={{ y: -8, opacity: 0 }} transition={{ duration: 0.18 }}>{caseData.local?.status || "nothing"}</motion.b>
                    </AnimatePresence>
                  </span>
                  <span className="chip">Razorpay says <b>{caseData.provider?.status || "nothing"}</b></span>
                </div>
              </header>
              <Lanes data={caseData} repaired={repaired} hovered={hovered} />
              {!inv && !running && (
                <div className="start">
                  <button className="btn primary big" onClick={investigate}>Investigate <kbd>I</kbd></button>
                  <span className="hint">{mode === "llm" ? "The AI will look things up one step at a time." : "The rules investigator reads the same four sources."}</span>
                </div>
              )}
              {running && <p className="hint pad">Investigating. Watch the notebook on the right.</p>}
              {inv && <Report inv={inv} busy={busy} onApprove={() => decide("approve")} onReject={() => decide("reject")} onHover={setHovered} />}
            </>
          )}
        </section>

        <Notebook steps={steps} running={running} inv={inv} mode={inv?.mode || mode} />
      </main>

      <AnimatePresence>{showScore && <Scoreboard evals={evals} onClose={() => setShowScore(false)} />}</AnimatePresence>
    </div>
  );
}
