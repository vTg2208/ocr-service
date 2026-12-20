"""Exercise the assistant through the authenticated HTTP API."""
import json
from datetime import timedelta

import httpx
from sqlalchemy import select

from app.db.jurisdiction_models import UserJurisdiction
from app.db.models import User, utcnow
from app.db.sensor_models import SensorDevice, SensorReading
from unittest.mock import patch

from app.config import get_settings
from unittest import TestCase
from tests import test_user_portal as portal


class AssistantTests(TestCase):
    def setUp(self):
        # Keep live environment credentials out of the test suite.
        mode = patch.object(get_settings(), "assistant_mode", "live")
        mode.start()
        self.addCleanup(mode.stop)
        portal.UserPortalTests.setUp(self)
    tearDown = portal.UserPortalTests.tearDown
    register = portal.UserPortalTests.register
    boundary = portal.UserPortalTests.boundary
    clear_limits = portal.UserPortalTests.clear_limits

    def ask(self, workspace="community", question="What should I prioritize?"):
        return self.client.post("/api/assistant/chat", json={"workspace": workspace, "messages": [
            {"role": "user", "content": question}
        ]})

    def test_anonymous_assistant_is_denied(self):
        self.assertEqual(self.ask().status_code, 401)

    def test_retrieval_is_fresh_and_owner_scoped(self):
        self.register()
        self.assertIn("Saved plots: 0", self.ask().text)
        self.assertEqual(self.client.post("/api/user/plots", json=self.boundary()).status_code, 201)
        self.assertIn("Saved plots: 1", self.ask().text)
        self.register("bob")
        response = self.ask("registry")
        self.assertEqual(response.headers["cache-control"], "no-store")
        events = [json.loads(line) for line in response.text.splitlines()]
        self.assertEqual(events[0]["mode"], "live")
        self.assertEqual(events[0]["sources"][0]["url"], "/my-plots")
        self.assertIn("Saved plots: 0", response.text)
        self.assertEqual(events[-1]["type"], "done")

    def test_model_failure_falls_back_to_live_data(self):
        self.register()
        settings = get_settings()
        with patch.object(settings, "assistant_mode", "model"), patch.object(settings, "assistant_model", "test"), patch(
            "app.api.assistant_routes.OpenAICompatibleProvider.stream", side_effect=RuntimeError("test failure")
        ):
            response = self.ask()
        self.assertIn('"type": "fallback"', response.text)
        self.assertIn("Saved plots: 0", response.text)
        self.assertNotIn("test failure", response.text)

    def test_model_stream_receives_only_bounded_context_and_produces_chunks(self):
        self.register()
        requests = []

        def model(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200, text=(
                'data: {"choices":[{"delta":{"content":"First "}}]}\n\n'
                'data: {"choices":[{"delta":{"content":"step"}}]}\n\n'
                'data: [DONE]\n\n'
            ))

        # Save the actual class before replacing the adapter's constructor.
        real_client = httpx.Client
        settings = get_settings()
        with patch.object(settings, "assistant_mode", "model"), patch.object(settings, "assistant_model", "test"), patch(
            "app.services.assistant.httpx.Client",
            side_effect=lambda **kwargs: real_client(transport=httpx.MockTransport(model)),
        ):
            response = self.ask()
        events = [json.loads(line) for line in response.text.splitlines()]
        self.assertEqual(events[0]["mode"], "model")
        self.assertEqual([event["text"] for event in events if event["type"] == "text"], ["First ", "step"])
        self.assertIn("Saved plots", requests[0]["messages"][0]["content"])
        self.assertNotIn("alice@example.com", str(requests))

    def test_monitoring_ignores_superseded_flags_and_out_of_scope_devices(self):
        self.register()
        now = utcnow()
        with self.factory() as db:
            user = db.scalar(select(User))
            user.role = "reviewer"
            device = SensorDevice(device_code="test-one", display_name="Test device",
                                  sensor_kind="water_quality", token_hash="unused", created_by=user.id)
            db.add(device)
            db.flush()
            for minutes, metric, flag in ((10, "ph", "above_reference"), (5, "ph", "within_reference"),
                                          (3, "turbidity_ntu", "above_reference")):
                db.add(SensorReading(device_id=device.id, metric=metric, value=8, unit="unit",
                                     measured_at=now - timedelta(minutes=minutes), quality_flag=flag,
                                     idempotency_key=str(minutes)))
            db.commit()
        self.assertIn("past 24 hours: 1", self.ask("monitoring").text)
        with self.factory() as db:
            user = db.scalar(select(User))
            db.add(UserJurisdiction(user_id=user.id, district="Test district", granted_by=user.id))
            db.commit()
        self.assertIn("past 24 hours: 0", self.ask("monitoring").text)

    def test_live_mode_distinguishes_supported_and_open_ended_questions(self):
        self.register()
        count = self.ask(question="How many plots do I have?").text
        guide = self.ask(question="How do I submit a plot?").text
        unsupported = self.ask(question="Explain photosynthesis").text
        self.assertIn("Saved plots: 0", count)
        self.assertNotIn("Open support requests", count)
        self.assertIn("Open the saved plot to submit it", guide)
        self.assertIn("outside the live-data tools", unsupported)
        self.assertNotIn("Saved plots", unsupported)

    def test_mode_status_requires_authentication_and_excludes_credentials(self):
        self.assertEqual(self.client.get("/api/assistant/status").status_code, 401)
        self.register()
        self.assertEqual(self.client.get("/api/assistant/status").json(), {"mode": "live"})
        settings = get_settings()
        with patch.object(settings, "assistant_mode", "model"), patch.object(settings, "assistant_model", "test-model"):
            self.assertEqual(self.client.get("/api/assistant/status").json(), {"mode": "model"})
