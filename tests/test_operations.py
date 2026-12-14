import copy
from contextlib import closing
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from datetime import datetime, timedelta, timezone

os.environ.setdefault("OPENROUTER_API_KEY", "offline-test-placeholder")
import config
import database
import main
import runs
import scheduler
import search
from fastapi.testclient import TestClient


class DatabaseCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = str(Path(self.temp.name) / "test.db")
        self.patch = patch.multiple(database, DB_NAME=self.path, DATABASE_URL=None)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        database.init_db()
        runs.init_runs()
        snapshot = copy.deepcopy(main.progress)
        self.addCleanup(lambda: (main.progress.clear(), main.progress.update(snapshot)))
        main.progress.update(running=False, run_id=None, state="idle", finished_at=None)
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)

    def add(self, title="Atlas robot navigation benchmark", url="https://openai.com/atlas", **kwargs):
        return database.add_topic(title, url, **kwargs)

    def test_run_results_and_approved_export_retain_evidence(self):
        record = self.add(status="Verified", trace_steps=[{"step": "fetch_article", "run_id": "first"}])
        self.add(url="https://openai.com/other", trace_steps=[{"step": "fetch_article", "run_id": "second"}])
        database.review_topic(record, "Approved")
        page = self.client.get("/api/topics", params={"run_id": "first"}).json()
        self.assertEqual([row["id"] for row in page["items"]], [record])
        row, = self.client.get("/export").json()
        self.assertEqual((row["review_decision"], row["evidence_status"]), ("Approved", "Source supported"))
        self.assertIn("Evidence status: Source supported", row["content_brief"])

    def test_manual_question_reaches_pipeline_and_history(self):
        with patch.object(main, "run_research", return_value={"saved": 0}) as pipeline:
            response = self.client.post("/api/research/run", params={"brief": "robot navigation", "max_topics": 5})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(pipeline.call_args.kwargs["brief"], "robot navigation")
        self.assertEqual(runs.history(1)[0]["brief"], "robot navigation")

    def test_normalized_urls_are_unique(self):
        self.add(url="https://openai.com/atlas?utm_source=email#section")
        self.assertTrue(database.url_exists("https://openai.com/atlas/"))
        with self.assertRaises(sqlite3.IntegrityError):
            self.add(url="https://openai.com/atlas/")
        self.assertEqual(len(database.get_topics()), 1)

    def test_trace_and_topic_rollback_together(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.add(trace_steps=[{"step": None}])
        self.assertEqual(database.get_topics(), [])
        self.assertFalse(database.url_exists("https://openai.com/atlas"))
        record = self.add(trace_steps=[{"step": "fetch_article", "run_id": "r", "result": "fetched"}])
        trace = database.get_topic_trace(record)
        self.assertEqual([s["step"] for s in trace], ["fetch_article", "save_record"])

    def test_review_and_undo_are_audited(self):
        record = self.add()
        first = database.review_topic(record, "Approved")
        restored = database.review_topic(record, undo_event=first["event_id"])
        self.assertEqual(restored["status"], "Needs Verification")
        with self.assertRaises(ValueError):
            database.review_topic(record, undo_event=first["event_id"])
        with closing(sqlite3.connect(self.path)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM review_events").fetchone()[0], 2)

    def test_filtered_pagination_and_counts(self):
        self.add(title="Atlas evidence report", primary_source_name="OpenAI", published_date="2026-11-20")
        self.add(title="Other report", url="https://arxiv.org/abs/2611.12345", status="Approved")
        data = database.page_topics("Pending", query="evidence", source="OpenAI", since="2026-11-01", page_size=1)
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["counts"]["Approved"], 1)
        self.assertEqual(len(data["items"]), 1)
        self.assertEqual(database.page_topics("All", page=2, page_size=1)["total"], 2)

    def test_whitespace_filters_do_not_hide_queue(self):
        self.add()
        self.assertEqual(database.page_topics("Needs Verification", query="   ", source="  ")["total"], 1)

    def test_manual_run_records_completion_and_refuses_overlap(self):
        first = main.begin_run(5)
        self.assertEqual(first["status"], "started")
        self.assertEqual(main.begin_run(5)["status"], "already_running")
        with patch.object(main, "run_research", return_value={"saved": 0, "failed": 0}):
            main.execute_pipeline(5)
        latest = runs.history(1)[0]
        self.assertEqual(latest["state"], "completed")
        self.assertFalse(latest["running"])
        self.assertIn("No new topics", latest["detail"])

    def test_parallel_triggers_only_start_once(self):
        results = []
        threads = [threading.Thread(target=lambda: results.append(main.begin_run(1))) for _ in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sum(r["status"] == "started" for r in results), 1)

    def test_failed_and_partial_results_are_not_success(self):
        for saved, expected in [(0, "failed"), (1, "partial")]:
            main.progress.update(running=False, finished_at=None)
            main.begin_run(2)
            with patch.object(main, "run_research", return_value={"saved": saved, "failed": 1, "search_failures": 2}):
                main.execute_pipeline(2)
            self.assertEqual(runs.history(1)[0]["state"], expected)
            self.assertTrue(main.progress["error"])

    def test_interrupted_run_is_recovered(self):
        main.begin_run(1)
        runs.recover_interrupted()
        self.assertEqual(runs.history(1)[0]["state"], "interrupted")

    def test_empty_completed_run_prevents_catchup(self):
        main.begin_run(1)
        with patch.object(main, "run_research", return_value={"saved": 0, "failed": 0}):
            main.execute_pipeline(1)
        with patch.object(scheduler.threading, "Thread") as thread:
            scheduler.catch_up_if_missed()
        thread.assert_not_called()

    def test_worker_ownership_is_exclusive(self):
        runs.acquire_worker()
        try:
            with self.assertRaises(RuntimeError):
                runs.acquire_worker()
        finally:
            runs.release_worker()
        runs.acquire_worker()
        runs.release_worker()

    def test_api_token_protects_reads_and_writes(self):
        with patch.object(config, "API_TOKEN", "test-secret"):
            for path in ("/api/research/runs", "/topics", "/export", "/docs"):
                self.assertEqual(self.client.get(path).status_code, 401)
            self.assertEqual(self.client.get("/topics", headers={"Authorization": "Bearer test-secret"}).status_code, 200)
            self.assertEqual(self.client.post("/api/research/run").status_code, 401)

    def test_foreign_origin_write_is_blocked(self):
        response = self.client.post("/api/research/run", headers={"Origin": "https://untrusted.example"})
        self.assertEqual(response.status_code, 403)

    def test_limits_and_date_filter_validation(self):
        self.assertEqual(self.client.post("/api/research/run?max_topics=100000").status_code, 422)
        self.assertEqual(self.client.get("/api/topics?since=nonsense").status_code, 422)
        self.assertEqual(self.client.get("/api/topics?page=0").status_code, 422)

    def test_api_undo_preserves_previous_status(self):
        record = self.add()
        decision = self.client.post(f"/topics/{record}/approve").json()
        response = self.client.post(f"/topics/{record}/undo?event_id={decision['event_id']}")
        self.assertEqual(response.json()["status"], "Needs Verification")

    def test_approval_exposes_record_through_existing_endpoints_without_direct_send(self):
        record = self.add(summary="The lab reports robot navigation results in forty indoor environments.")
        with patch("requests.post") as outbound:
            decision = self.client.post(f"/topics/{record}/approve")
        self.assertEqual(decision.status_code, 200)
        self.assertEqual(decision.json()["status"], "Approved")
        outbound.assert_not_called()
        topics = self.client.get("/topics?status=Approved").json()
        self.assertEqual([topic["id"] for topic in topics], [record])
        exported = self.client.get("/export").json()
        self.assertEqual(exported[0]["title"], topics[0]["title"])
        self.assertIn("content_brief", exported[0])

    def test_cooldown_limits_manual_runs(self):
        main.progress.update(finished_at=time.time())
        with patch.object(config, "RUN_COOLDOWN", 60):
            response = self.client.post("/api/research/run")
        self.assertEqual(response.status_code, 429)

    def test_ready_checks_database(self):
        self.assertEqual(self.client.get("/ready").status_code, 200)
        with patch.object(database, "get_connection", side_effect=RuntimeError("offline")):
            self.assertEqual(self.client.get("/ready").status_code, 503)
            self.assertEqual(self.client.get("/health").status_code, 200)

    def test_full_startup_and_dashboard_assets(self):
        with patch.object(config, "SCHEDULER_ENABLED", False):
            with TestClient(main.app) as client:
                self.assertEqual(client.get("/").status_code, 200)
                self.assertEqual(client.get("/static/app.js").status_code, 200)
                self.assertEqual(client.get("/static/styles.css").status_code, 200)
                self.assertEqual(client.get("/api/research/runs").json(), [])
                self.assertFalse(client.get("/api/schedule").json()["enabled"])
        self.assertIsNone(runs._owner)

    def test_upgrade_backs_up_existing_database(self):
        self.add()
        with closing(sqlite3.connect(self.path)) as conn:
            conn.execute("PRAGMA user_version=0")
        database.init_db()
        backups = list((Path(self.path).parent / "backups").glob("*.db"))
        self.assertEqual(len(backups), 1)
        with closing(sqlite3.connect(backups[0])) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM topics").fetchone()[0], 1)
        database.init_db()
        self.assertEqual(len(list((Path(self.path).parent / "backups").glob("*.db"))), 1)

    def test_csv_formula_cells_are_neutralized(self):
        self.add(title="=HYPERLINK(1)", status="Approved")
        response = self.client.get("/export?format=csv")
        self.assertIn("'=HYPERLINK", response.text)

    def test_handoff_export_includes_evidence_and_source_links(self):
        self.add(status="Approved", summary="The lab reports robot navigation measurements across forty indoor environments.",
                 primary_source_url="https://openai.com/atlas", evidence="Source quotations require review.")
        exported = self.client.get("/export").json()[0]
        self.assertIn("content_brief", exported)
        self.assertIn("Source quotations require review.", exported["content_brief"])
        self.assertIn("https://openai.com/atlas", exported["content_brief"])

    def test_refresh_brief_persists_text_and_trace(self):
        record = self.add(status="Approved", summary="Old summary")
        changes = {"summary":"The lab reports robot navigation measurements across forty indoor environments.",
                   "key_points":"- Source-reported fact: Forty environments.","evidence":"Extractive fallback from source.",
                   "confidence":"low","confidence_reason":"Human review required.","status":"Needs Verification"}
        with patch.object(main, "refresh_analysis", return_value=changes):
            response = self.client.post(f"/api/topics/{record}/brief/refresh")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(database.get_topic_by_id(record)["summary"],changes["summary"])
        self.assertEqual(database.get_topic_by_id(record)["status"],"Needs Verification")
        self.assertEqual(database.get_topic_trace(record)[-1]["step"],"refresh_brief")
        copied = self.client.get(f"/api/topics/{record}/brief").json()
        self.assertIn(changes["summary"], copied["content_brief"])

    def test_refresh_does_not_overwrite_a_concurrent_review(self):
        record = self.add()
        original = database.get_topic_by_id(record)
        database.review_topic(record,"Approved")
        changes = {field:original.get(field) for field in ("summary","key_points","evidence","confidence","confidence_reason","status")}
        with self.assertRaises(ValueError):
            database.update_brief(original,changes)
        self.assertEqual(database.get_topic_by_id(record)["status"],"Approved")


class DateAndSearchTests(unittest.TestCase):
    def test_new_model_version_is_not_discarded_as_duplicate(self):
        from processing import is_title_duplicate
        self.assertFalse(is_title_duplicate("GPT-5 coding benchmark results", ["GPT-4 coding benchmark results"]))
        self.assertTrue(is_title_duplicate("GPT-5 coding benchmark results", ["GPT-5 coding benchmark results"]))

    def test_publication_dates_are_parsed(self):
        today = datetime.now(timezone.utc).date()
        self.assertEqual(search.parse_and_validate_date(today.isoformat(), ""), today.isoformat())
        for value in ("not-a-date-2026", "2026-99-99", (today + timedelta(days=10)).isoformat(), "2000-01-01"):
            self.assertEqual(search.parse_and_validate_date(value, ""), "INVALID_YEAR")
        self.assertIsNone(search.parse_and_validate_date(None, "https://openai.com/example"))

    def test_search_failure_is_not_empty_success(self):
        with patch.object(search, "get_tavily_client", return_value=None):
            with self.assertRaises(search.SearchError):
                search.search_topic("example")

    def test_search_retries_a_timeout_once(self):
        client = Mock()
        client.search.side_effect = [search.TavilyTimeout(60), {"results": []}]
        with patch.object(search, "get_tavily_client", return_value=client), patch.object(search.time, "sleep"):
            self.assertEqual(search.search_topic("example"), [])
        self.assertEqual(client.search.call_count, 2)

    def test_search_keeps_permanent_failures_visible_without_retry(self):
        client = Mock()
        client.search.side_effect = search.requests.exceptions.HTTPError(
            response=Mock(status_code=401)
        )
        with patch.object(search, "get_tavily_client", return_value=client):
            with self.assertRaises(search.SearchError):
                search.search_topic("example")
        client.search.assert_called_once()

    def test_discovery_counts_search_failures(self):
        with patch.object(search, "BASE_QUERIES", ["example"]), patch.object(search, "SOURCES", []), \
             patch.object(search, "search_topic", side_effect=search.SearchError("offline")):
            self.assertEqual(search.run_all_searches(), [])
            self.assertEqual(len(search.get_search_errors()), 1)
        search.SEARCH_ERRORS.clear()


if __name__ == "__main__":
    unittest.main()
