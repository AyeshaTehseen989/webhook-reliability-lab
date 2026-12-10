"""HTTP layer and the eval harness."""
import json
import os

from fastapi.testclient import TestClient

from app.main import app
from copilot.evals.run import as_markdown, run, score, summarize
from copilot.evals.generate import populate

from .copilot_helpers import CopilotTestCase


class ApiTests(CopilotTestCase):
    def setUp(self):
        super().setUp()
        self.load_incidents()
        self.client = TestClient(app)

    def test_status_and_incidents(self):
        self.assertEqual(self.client.get("/copilot/status").json()["mode"], "rules")
        incidents = self.client.get("/copilot/incidents").json()
        self.assertTrue(incidents)
        self.assertTrue(all(i["investigation"] is None for i in incidents))

    def test_investigate_then_approve_over_http(self):
        pid = self.first("lost_event").payment_id
        record = self.client.post("/copilot/investigations", json={"payment_id": pid}).json()
        self.assertEqual(record["status"], "awaiting_approval")
        done = self.client.post(f"/copilot/investigations/{record['id']}/approve").json()
        self.assertEqual(done["status"], "applied")
        case = self.client.get(f"/copilot/payments/{pid}/case").json()
        self.assertEqual(case["local"]["status"], case["provider"]["status"])
        self.assertEqual(self.client.post(f"/copilot/investigations/{record['id']}/approve").status_code, 200)

    def test_approve_errors_map_to_http_codes(self):
        self.assertEqual(self.client.post("/copilot/investigations/nope/approve").status_code, 404)
        pid = self.first("unexplained_drift").payment_id
        record = self.client.post("/copilot/investigations", json={"payment_id": pid}).json()
        self.assertEqual(self.client.post(f"/copilot/investigations/{record['id']}/approve").status_code, 409)

    def test_llm_mode_without_a_key_is_a_clear_400(self):
        pid = self.first("lost_event").payment_id
        r = self.client.post("/copilot/investigations", json={"payment_id": pid, "mode": "llm"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("ANTHROPIC_API_KEY", r.json()["detail"])

    def test_stream_sends_steps_then_done(self):
        pid = self.first("lost_event").payment_id
        events = []
        with self.client.stream("POST", "/copilot/investigations/stream", json={"payment_id": pid}) as r:
            kind = None
            for line in r.iter_lines():
                if line.startswith("event: "):
                    kind = line[7:]
                elif line.startswith("data: "):
                    events.append((kind, json.loads(line[6:])))
        kinds = [k for k, _ in events]
        self.assertEqual(kinds[-1], "done")
        self.assertEqual(kinds.count("step"), 9)   # 4 tools x (call + result) + the report
        self.assertEqual(events[-1][1]["status"], "awaiting_approval")

    def test_demo_seeding_is_off_by_default(self):
        self.assertEqual(self.client.post("/copilot/demo/seed", json={}).status_code, 403)
        os.environ["COPILOT_DEMO"] = "1"
        r = self.client.post("/copilot/demo/seed", json={"n": 10, "seed": 99})
        self.assertEqual(r.json()["created"], 10)
        ids = {i["payment_id"] for i in self.client.get("/copilot/incidents").json()}
        self.assertTrue(any(p.startswith("pay_e99_") for p in ids))
        self.assertTrue(any(p.startswith("pay_e3_") for p in ids))   # earlier data was kept, not wiped


class EvalTests(CopilotTestCase):
    def test_rules_eval_runs_and_reports_zero_unsafe_fixes(self):
        result = run("rules", n=45, seed=11, save_dir=os.path.join(self._tmp.name, "out"))
        self.assertEqual(result["n"], 45)
        self.assertEqual(result["wrong_fix_offered"], 0)
        self.assertEqual(result["no_report"], 0)
        self.assertGreaterEqual(result["root_cause_accuracy_pct"], 95)
        self.assertTrue(os.path.exists(os.path.join(self._tmp.name, "out", "results_rules.json")))
        self.assertIn("| Metric | Value |", as_markdown(result))

    def test_scoring_flags_a_wrong_fix(self):
        self.load_incidents(n=20, seed=2)
        label = self.first("unexplained_drift")
        record = {"report": {"root_cause": "lost_event", "target_status": "captured", "proposed_action": "advance_to_provider_status"},
                  "policy": {"effective_action": "advance_to_provider_status"}, "ungrounded": [], "trace": [],
                  "usage": {}, "duration_ms": 1}
        row = score(label, record)
        self.assertTrue(row["wrong_fix_offered"])
        self.assertFalse(row["action_ok"])
        self.assertEqual(summarize([row])["wrong_fix_offered"], 1)
