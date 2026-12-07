import os
import unittest
from unittest.mock import patch

os.environ.setdefault("OPENROUTER_API_KEY", "offline-test-placeholder")

from fastapi.testclient import TestClient
import main


class TraceTests(unittest.TestCase):
    def setUp(self):
        # No lifespan context: no scheduler, migrations, or research runs.
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)

    def test_missing_trace_is_explicit_and_has_no_invented_steps(self):
        topic = {"id": 42, "title": "Old topic", "confidence": "high",
                 "primary_source_url": "https://openai.com/example", "status": "Verified"}
        with patch.object(main, "get_topic_by_id", return_value=topic), \
             patch.object(main, "get_topic_trace", return_value=[]):
            response = self.client.get("/api/research/42/trace")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertFalse(data["trace_available"])
        self.assertEqual(data["steps"], [])
        self.assertIn("Trace unavailable", data["trace_message"])
        self.assertEqual(topic["status"], "Verified")

    def test_recorded_steps_are_returned_unchanged(self):
        steps = [{"id": 1, "step": "trace_primary", "result": "not found"}]
        with patch.object(main, "get_topic_by_id", return_value={"id": 42}), \
             patch.object(main, "get_topic_trace", return_value=steps):
            data = self.client.get("/api/research/42/trace").json()
        self.assertTrue(data["trace_available"])
        self.assertIsNone(data["trace_message"])
        self.assertEqual(data["steps"], steps)

    def test_unknown_topic_still_returns_404(self):
        with patch.object(main, "get_topic_by_id", return_value=None), \
             patch.object(main, "get_topic_trace") as trace:
            response = self.client.get("/api/research/999/trace")
        self.assertEqual(response.status_code, 404)
        trace.assert_not_called()


if __name__ == "__main__":
    unittest.main()
