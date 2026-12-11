import os
import tempfile
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from app.main import app
from app.providers import SimulatedProvider
from copilot import api as copilot_api


class FreshCloneTests(unittest.TestCase):
    def test_incidents_is_empty_when_provider_state_file_is_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = SimulatedProvider(os.path.join(tmp, "provider_state.json"))
            with mock.patch.object(copilot_api, "_provider", return_value=missing), \
                 mock.patch.object(copilot_api.store, "latest_by_payment", return_value={}):
                response = TestClient(app).get("/copilot/incidents")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [])