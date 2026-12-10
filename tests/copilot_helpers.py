"""Shared setup for the copilot tests: a throwaway DB filled with labelled incidents."""
import logging
import os

from app.providers import SimulatedProvider
from copilot.evals.generate import populate, write_provider_state

from .helpers import DBTestCase

COPILOT_KEYS = ["COPILOT_MODE", "COPILOT_PROVIDER", "COPILOT_DEMO", "ANTHROPIC_API_KEY", "COPILOT_RESULTS_DIR"]


class CopilotTestCase(DBTestCase):
    def setUp(self):
        super().setUp()
        logging.getLogger("app.webhook_service").setLevel(logging.CRITICAL)  # injected failures are expected
        self._saved_copilot = {k: os.environ.get(k) for k in COPILOT_KEYS}
        os.environ["COPILOT_MODE"] = "rules"
        os.environ["COPILOT_PROVIDER"] = "simulated"
        os.environ.pop("ANTHROPIC_API_KEY", None)
        os.environ["COPILOT_RESULTS_DIR"] = os.path.join(self._tmp.name, "results")

    def tearDown(self):
        for key, value in self._saved_copilot.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        super().tearDown()

    def load_incidents(self, n=45, seed=3):
        labels, truth = populate(n, seed)
        write_provider_state(truth)
        self.by_scenario = {}
        for label in labels:
            self.by_scenario.setdefault(label.scenario, []).append(label)
        self.provider = SimulatedProvider(os.environ["PROVIDER_STATE_FILE"])
        return labels

    def first(self, scenario):
        return self.by_scenario[scenario][0]

    def lost_with_events(self, scenario="lost_event"):
        """A payment of this scenario that received at least one event (some lose their only event)."""
        from copilot.tools import ReadOnlyTools
        for label in self.by_scenario[scenario]:
            if ReadOnlyTools(label.payment_id, self.provider).get_events():
                return label
        raise AssertionError("no such payment in this data set")
