"""Approving: the only path that changes data, and the ways it must refuse."""
from app.queries import list_reconciliation_log
from app.reconcile import reconcile
from copilot import store
from copilot.apply import ApprovalError, approve, reject
from copilot.detect import detect_incidents
from copilot.readonly import connect_readonly
from copilot.service import run_investigation

from .copilot_helpers import CopilotTestCase


def status_of(pid):
    with connect_readonly() as conn:
        row = conn.execute("SELECT status FROM payments WHERE id = ?", (pid,)).fetchone()
    return row["status"] if row else None


class ApprovalTests(CopilotTestCase):
    def setUp(self):
        super().setUp()
        self.load_incidents()

    def propose(self, scenario="lost_event"):
        pid = self.first(scenario).payment_id
        return pid, run_investigation(pid, mode="rules", provider=self.provider)

    def test_investigating_changes_nothing_until_a_human_approves(self):
        pid, record = self.propose()
        self.assertEqual(record["status"], "awaiting_approval")
        self.assertNotEqual(status_of(pid), self.first("lost_event").expected_target)

    def test_approval_applies_the_providers_status_and_is_audited(self):
        for scenario in ("lost_event", "event_processing_failed", "event_rejected_malformed"):
            pid, record = self.propose(scenario)
            done = approve(record["id"], provider=self.provider)
            self.assertEqual(done["status"], "applied", scenario)
            self.assertEqual(status_of(pid), self.first(scenario).expected_target, scenario)
            log = [r for r in list_reconciliation_log() if r["payment_id"] == pid]
            self.assertTrue(log and log[0]["action"].startswith("copilot_"), scenario)
        self.assertNotIn(pid, {i["payment_id"] for i in detect_incidents(self.provider)})

    def test_approving_twice_applies_once(self):
        pid, record = self.propose()
        approve(record["id"], provider=self.provider)
        before = len(list_reconciliation_log())
        again = approve(record["id"], provider=self.provider)
        self.assertEqual(again["status"], "applied")
        self.assertEqual(len(list_reconciliation_log()), before)

    def test_stale_proposal_is_refused_when_the_records_changed(self):
        pid, record = self.propose()
        reconcile(self.provider)                      # the normal reconciliation job fixed it first
        with self.assertRaises(ApprovalError) as ctx:
            approve(record["id"], provider=self.provider)
        self.assertEqual(ctx.exception.code, 409)
        self.assertEqual(store.get(record["id"])["status"], "stale")

    def test_nothing_to_approve_for_cases_that_need_a_human(self):
        _, record = self.propose("unexplained_drift")
        self.assertEqual(record["status"], "needs_human")
        with self.assertRaises(ApprovalError) as ctx:
            approve(record["id"], provider=self.provider)
        self.assertEqual(ctx.exception.code, 409)

    def test_unknown_investigation_is_a_404(self):
        with self.assertRaises(ApprovalError) as ctx:
            approve("nope", provider=self.provider)
        self.assertEqual(ctx.exception.code, 404)

    def test_reject_closes_the_proposal_without_changing_data(self):
        pid, record = self.propose()
        before = status_of(pid)
        done = reject(record["id"], "not now")
        self.assertEqual(done["status"], "rejected")
        self.assertEqual(status_of(pid), before)
        with self.assertRaises(ApprovalError):
            approve(record["id"], provider=self.provider)
