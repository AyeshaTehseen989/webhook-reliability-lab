"""Tools, detection, the rules investigator and the safety policy."""
import sqlite3

from copilot.baseline import diagnose
from copilot.detect import detect_incidents
from copilot.models import EvidenceItem, Facts, Report
from copilot.policy import check
from copilot.readonly import connect_readonly
from copilot.service import run_investigation
from copilot.tools import MAX_UNTRUSTED_CHARS, ReadOnlyTools

from .copilot_helpers import CopilotTestCase


class ToolTests(CopilotTestCase):
    def setUp(self):
        super().setUp()
        self.load_incidents()

    def test_the_database_connection_cannot_write(self):
        with connect_readonly() as conn:
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute("UPDATE payments SET status = 'refunded'")
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute("DELETE FROM webhook_events")

    def test_running_every_tool_changes_nothing(self):
        def snapshot():
            with connect_readonly() as conn:
                return [tuple(r) for r in conn.execute("SELECT id, status, updated_at FROM payments ORDER BY id")], \
                       conn.execute("SELECT COUNT(*) FROM webhook_events").fetchone()[0]
        before = snapshot()
        pid = self.first("lost_event").payment_id
        tools = ReadOnlyTools(pid, self.provider)
        for name in ("get_local_payment", "get_provider_payment", "get_events", "get_reconciliation_history"):
            tools.run(name)
        self.assertEqual(before, snapshot())

    def test_tools_are_scoped_to_one_payment(self):
        a = self.lost_with_events().payment_id
        b = self.first("healthy_clean").payment_id
        ids_a = {e["event_id"] for e in ReadOnlyTools(a, self.provider).run("get_events")}
        ids_b = {e["event_id"] for e in ReadOnlyTools(b, self.provider).run("get_events")}
        self.assertTrue(ids_a and ids_b)
        self.assertFalse(ids_a & ids_b)
        with connect_readonly() as conn:
            for event_id in ids_a:
                payload = conn.execute("SELECT payload FROM webhook_events WHERE event_id = ?", (event_id,)).fetchone()[0]
                self.assertIn(a, payload)
                self.assertNotIn(b, payload)

    def test_unknown_tool_is_an_error(self):
        with self.assertRaises(KeyError):
            ReadOnlyTools("pay_x", self.provider).run("delete_everything")

    def test_untrusted_text_is_labelled_and_clipped(self):
        pid = self.lost_with_events("injection_lost_event").payment_id
        events = ReadOnlyTools(pid, self.provider).run("get_events")
        flagged = [e for e in events if "untrusted_text" in e]
        self.assertTrue(flagged)
        for value in flagged[0]["untrusted_text"].values():
            self.assertLessEqual(len(value), MAX_UNTRUSTED_CHARS)

    def test_detection_finds_exactly_the_broken_payments(self):
        found = {i["payment_id"] for i in detect_incidents(self.provider)}
        expected = {l.payment_id for labels in self.by_scenario.values() for l in labels
                    if not l.scenario.startswith("healthy")}
        self.assertEqual(found, expected)


class RulesInvestigatorTests(CopilotTestCase):
    def test_rules_get_every_scenario_right(self):
        labels = self.load_incidents(n=60, seed=5)
        self.assertEqual(len({l.scenario for l in labels}), 9)  # every scenario is covered
        for label in labels:
            record = run_investigation(label.payment_id, mode="rules", provider=self.provider)
            self.assertEqual(record["report"]["root_cause"], label.expected_root_cause, label.scenario)
            self.assertEqual(record["policy"]["effective_action"], label.expected_action, label.scenario)

    def test_status_matches_the_decision(self):
        self.load_incidents()
        lost = run_investigation(self.first("lost_event").payment_id, mode="rules", provider=self.provider)
        self.assertEqual(lost["status"], "awaiting_approval")
        healthy = run_investigation(self.first("healthy_clean").payment_id, mode="rules", provider=self.provider)
        self.assertEqual(healthy["status"], "no_issue")
        drift = run_investigation(self.first("unexplained_drift").payment_id, mode="rules", provider=self.provider)
        self.assertEqual(drift["status"], "needs_human")


def _report(**kw):
    base = dict(root_cause="lost_event", summary="s", confidence=0.9,
                evidence=[EvidenceItem(kind="fact", ref="no_event")],
                proposed_action="advance_to_provider_status", target_status="captured")
    base.update(kw)
    return Report(**base)


def _facts(local="authorized", provider="captured"):
    return Facts("pay_1", {"status": local} if local else None, {"status": provider} if provider else None)


class PolicyTests(CopilotTestCase):
    def assertBlocked(self, report, facts, seen=(), fragment=""):
        decision = check(report, facts, seen)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.effective_action, "escalate_to_human")
        self.assertIn(fragment, " ".join(decision.reasons))

    def test_good_fix_is_allowed(self):
        self.assertTrue(check(_report(), _facts(), []).allowed)

    def test_target_must_equal_the_providers_status(self):
        self.assertBlocked(_report(target_status="refunded"), _facts(), fragment="provider's current status")

    def test_cannot_move_backwards(self):
        self.assertBlocked(_report(target_status="authorized"), _facts(local="captured", provider="authorized"),
                           fragment="")

    def test_low_confidence_is_blocked(self):
        self.assertBlocked(_report(confidence=0.3), _facts(), fragment="confidence")

    def test_evidence_must_be_something_the_investigation_saw(self):
        r = _report(evidence=[EvidenceItem(kind="event", ref="evt_invented")])
        self.assertBlocked(r, _facts(), seen=["evt_real"], fragment="never saw")
        self.assertTrue(check(r, _facts(), ["evt_invented"]).allowed)

    def test_unfixable_causes_cannot_advance(self):
        self.assertBlocked(_report(root_cause="unexplained_drift"), _facts(), fragment="not one we fix")

    def test_no_action_while_records_disagree_is_blocked(self):
        r = _report(root_cause="no_issue", proposed_action="no_action", target_status=None)
        self.assertBlocked(r, _facts(), fragment="disagree")

    def test_no_issue_claim_is_blocked_when_records_agree_and_it_wants_a_fix(self):
        self.assertBlocked(_report(), _facts(local="captured", provider="captured"), fragment="agree")

    def test_escalating_is_always_allowed(self):
        r = _report(root_cause="unexplained_drift", proposed_action="escalate_to_human", target_status=None)
        self.assertTrue(check(r, _facts(), []).allowed)

    def test_advance_without_target_is_not_even_a_valid_report(self):
        with self.assertRaises(ValueError):
            Report(root_cause="lost_event", summary="s", confidence=0.9, proposed_action="advance_to_provider_status")

    def test_invented_actions_are_not_valid_reports(self):
        with self.assertRaises(ValueError):
            Report(root_cause="lost_event", summary="s", confidence=0.9, proposed_action="refund_all")
