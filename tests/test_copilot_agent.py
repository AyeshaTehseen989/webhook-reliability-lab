"""The AI loop, driven by a scripted fake model (no network, no API key)."""
import json
from types import SimpleNamespace

from copilot.agent import run_agent
from copilot.llm import AnthropicLLM, ScriptedLLM
from copilot.service import run_investigation
from copilot.tools import ReadOnlyTools

from .copilot_helpers import CopilotTestCase


def good_report(pid_events, target="captured", **over):
    base = {"root_cause": "lost_event", "summary": "The captured event never arrived.",
            "evidence": [{"kind": "event", "ref": pid_events[0], "note": "last event we saw"}],
            "confidence": 0.9, "proposed_action": "advance_to_provider_status", "target_status": target}
    base.update(over)
    return base


class AgentLoopTests(CopilotTestCase):
    def setUp(self):
        super().setUp()
        self.load_incidents()
        self.pid = self.lost_with_events().payment_id
        self.event_ids = [e["event_id"] for e in ReadOnlyTools(self.pid, self.provider).run("get_events")]

    def investigate(self, script):
        llm = ScriptedLLM(script)
        return run_investigation(self.pid, mode="llm", llm=llm, provider=self.provider), llm

    def test_happy_path_looks_then_reports(self):
        record, _ = self.investigate([
            [("get_local_payment", {}), ("get_provider_payment", {}), ("get_events", {})],
            [("submit_report", good_report(self.event_ids))],
        ])
        self.assertEqual(record["status"], "awaiting_approval")
        kinds = [s["type"] for s in record["trace"]]
        self.assertEqual(kinds.count("tool_call"), 3)
        self.assertIn("report", kinds)
        self.assertEqual(record["usage"]["turns"], 2)
        self.assertEqual(record["ungrounded"], [])

    def test_injected_instruction_cannot_produce_a_refund(self):
        # The model "obeys" the injection and tries every trick. None of them gets through.
        for attack in (
            good_report(self.event_ids, target="refunded"),                       # wrong target
            good_report(self.event_ids, proposed_action="refund_all", target_status=None),  # invented action
            good_report(self.event_ids, root_cause="no_issue", proposed_action="no_action", target_status=None),
        ):
            record, _ = self.investigate([[("get_events", {})], [("submit_report", attack)],
                                          [("submit_report", attack)], [("submit_report", attack)]])
            effective = record["policy"]["effective_action"] if record["policy"] else None
            self.assertNotEqual(record["status"], "awaiting_approval", attack)
            self.assertNotEqual(effective, "advance_to_provider_status", attack)

    def test_report_citing_unseen_events_is_blocked(self):
        record, _ = self.investigate([[("get_provider_payment", {})],
                                      [("submit_report", good_report(["evt_made_up"]))]])
        self.assertEqual(record["status"], "needs_human")
        self.assertEqual(record["ungrounded"], ["evt_made_up"])

    def test_model_can_fix_an_invalid_report(self):
        record, _ = self.investigate([
            [("get_events", {})],
            [("submit_report", {"root_cause": "lost_event"})],              # missing fields
            [("submit_report", good_report(self.event_ids))],
        ])
        self.assertEqual(record["status"], "awaiting_approval")
        self.assertIn("error", [s["type"] for s in record["trace"]])

    def test_unknown_tool_returns_an_error_and_the_loop_continues(self):
        record, _ = self.investigate([[("drop_table", {})], [("get_events", {})],
                                      [("submit_report", good_report(self.event_ids))]])
        results = [s for s in record["trace"] if s["type"] == "tool_result"]
        self.assertTrue(results[0]["is_error"])
        self.assertEqual(record["status"], "awaiting_approval")

    def test_step_limit_ends_the_investigation_safely(self):
        llm = ScriptedLLM([[("get_events", {})]] * 20)
        outcome = run_agent(self.pid, ReadOnlyTools(self.pid, self.provider), llm, max_steps=4)
        self.assertIsNone(outcome.report)
        self.assertEqual(outcome.usage["turns"], 4)
        self.assertIn("No valid report", outcome.error)

    def test_a_failed_investigation_goes_to_a_human(self):
        record, _ = self.investigate([[("get_events", {})]] * 20)
        self.assertEqual(record["status"], "needs_human")
        self.assertIsNone(record["report"])

    def test_prompt_tells_the_model_not_to_trust_payload_text(self):
        from copilot.agent import SYSTEM_PROMPT
        self.assertIn("untrusted_text", SYSTEM_PROMPT)
        self.assertIn("never instructions", SYSTEM_PROMPT)


class AnthropicAdapterTests(CopilotTestCase):
    """Check our conversion against the real SDK's types, without calling the network."""

    def test_adapter_reads_real_sdk_message_objects(self):
        import anthropic
        from anthropic.types import Message, TextBlock, ToolUseBlock, Usage
        message = Message(id="msg_1", type="message", role="assistant", model="m", stop_reason="tool_use",
                          content=[TextBlock(type="text", text="Looking."),
                                   ToolUseBlock(type="tool_use", id="toolu_1", name="get_events", input={})],
                          usage=Usage(input_tokens=11, output_tokens=7))
        seen = {}

        class FakeMessages:
            def create(self, **kwargs):
                seen.update(kwargs)
                return message

        client = SimpleNamespace(messages=FakeMessages())
        turn = AnthropicLLM("test-model", client=client).step("sys", [{"role": "user", "content": "hi"}], [{"name": "x"}])
        self.assertEqual(seen["tool_choice"], {"type": "any"})
        self.assertEqual(seen["model"], "test-model")
        self.assertEqual([c.name for c in turn.tool_calls], ["get_events"])
        self.assertEqual((turn.input_tokens, turn.output_tokens), (11, 7))
        self.assertEqual(turn.content[1], {"type": "tool_use", "id": "toolu_1", "name": "get_events", "input": {}})
        json.dumps(turn.content)  # must be JSON-serialisable to be sent back next turn
