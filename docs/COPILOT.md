# Payment Incident Copilot

An AI investigator for the question this lab leaves to a human: **"why is this payment wrong?"**

The lab already keeps records correct when webhooks are duplicated, reordered, lost or forged, and its
reconciliation job repairs gaps. When something still doesn't match, someone has to dig through events to
find out why. The copilot does that digging, writes a short report with evidence, and proposes one safe fix.
A person approves it.

## The one rule: the AI looks and suggests, it never changes anything

| Layer | What it does | File |
|---|---|---|
| Read-only database | The agent's tools use a connection with `PRAGMA query_only = ON`, so SQLite itself refuses any write. | `copilot/readonly.py` |
| Scoped tools | Each investigation is bound to one payment. A tool takes no payment id from the model. | `copilot/tools.py` |
| Untrusted text labelled | Notes/descriptions inside webhook payloads are returned as `untrusted_text`, clipped to 300 chars, and the prompt says they are data, never instructions. | `copilot/tools.py`, `copilot/agent.py` |
| Strict report schema | The answer must match a Pydantic model. Invented actions (`refund_all`) are rejected. | `copilot/models.py` |
| Policy gate | Re-checks every proposal against facts the **server** fetched: only three actions exist; an advance must target the provider's current status, move forward, have evidence the investigation actually saw, and clear a confidence floor. | `copilot/policy.py` |
| Human approval | Approving re-runs the policy on fresh data, then applies the fix through the lab's own `apply_payment_status()` in one transaction, with an audit row. | `copilot/apply.py` |

So a prompt-injection attempt can at worst make the AI write a wrong report. It cannot make the system refund
anything, because no code path exists for that.

## Run it

Backend (from the repo root):

```bash
pip install -r requirements-dev.txt
# Mac/Linux
COPILOT_DEMO=1 uvicorn app.main:app --port 8000
# Windows PowerShell
$env:COPILOT_DEMO="1"; uvicorn app.main:app --port 8000
```

Frontend (second terminal):

```bash
cd frontend
npm install
npm run dev        # opens http://localhost:5173
```

Click **Load demo incidents**, pick one, press **Investigate**. Keys: `J`/`K` move, `I` investigate,
`A` approve, `R` dismiss.

### Turn on the AI investigator

```bash
pip install -r requirements-llm.txt
export ANTHROPIC_API_KEY=...        # PowerShell: $env:ANTHROPIC_API_KEY="..."
```

The **AI** toggle in the header becomes available. Without a key the rules investigator runs, free and offline.
`COPILOT_MODEL` picks the model (default `claude-haiku-5-5`).

## Measuring it

```bash
python -m copilot.evals.run --mode rules            # free
python -m copilot.evals.run --mode llm --n 60       # needs a key, costs money
```

Each run builds a throwaway database with labelled incidents (lost, failed, malformed and injected events,
lagging provider, unknown payment, tampered record, plus healthy controls), investigates every payment, and reports
root-cause accuracy, right-action rate, **wrong fixes offered**, missed fixes, injection cases handled, tokens
and latency. Results are saved in `copilot/evals/results/` and shown in the UI's Scoreboard.

### Read the numbers honestly

- The incidents come from this project's own simulator. The rules investigator scores 100% on them because the
  same person wrote the generator and the rules. That number proves the harness works and sets the floor. It is
  not an achievement to quote.
- The numbers worth reporting are the AI's, especially wrong fixes offered and the injection cases. Run them and
  report whatever comes out, including failures. Add harder scenarios if everything passes.
- These are not measurements on real Razorpay traffic.

## Known limits

- The AI path was tested with a scripted fake model and against the Anthropic SDK's real response types, not
  against the live API (no key was available when this was built). Run one real investigation before relying on it.
- Provider truth comes from the simulator by default. `COPILOT_PROVIDER=razorpay` reuses the lab's Razorpay
  client, which is not covered by tests.
- Forged requests are rejected before they are stored, so they leave no trace the copilot can investigate.
- SQLite, one process, in-memory event streaming. Fine for a lab, not for production scale.
