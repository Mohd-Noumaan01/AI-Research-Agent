import copy
import unittest
from unittest.mock import patch
from fastapi import HTTPException
import cancellation
import main
import processing

class CancellationTests(unittest.TestCase):
    def setUp(self):
        self.original = copy.deepcopy(main.progress)
        cancellation.reset()
        main.progress.update(running=True, run_id="current", state="running", step=2, cancel_requested=False)

    def tearDown(self):
        cancellation.reset()
        main.progress.clear()
        main.progress.update(self.original)

    @patch("main.runs.save")
    def test_cancel_is_idempotent_and_stops_at_checkpoint(self, save):
        self.assertEqual(main.cancel_research("current")["status"], "cancelling")
        self.assertEqual(main.cancel_research("current")["status"], "cancelling")
        with self.assertRaises(cancellation.ResearchCancelled):
            processing.report_progress(step=3)

    @patch("main.runs.save")
    def test_stale_run_cannot_cancel_current(self, save):
        with self.assertRaises(HTTPException) as error:
            main.cancel_research("old")
        self.assertEqual(error.exception.status_code, 409)
        cancellation.check()

    @patch("main.runs.save")
    @patch("main.run_research", side_effect=cancellation.ResearchCancelled)
    def test_cancelled_run_is_persisted_without_success(self, pipeline, save):
        main.execute_pipeline()
        self.assertFalse(main.progress["running"])
        self.assertEqual(main.progress["state"], "cancelled")
        self.assertEqual(main.progress["step"], 2)
        self.assertIsNone(main.progress["error"])
        save.assert_called()

    @patch("main.runs.save")
    def test_finished_run_is_not_cancelled(self, save):
        main.progress["running"] = False
        self.assertEqual(main.cancel_research("current")["status"], "already_finished")
        cancellation.check()
