import contextlib
import io
import os
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("OPENROUTER_API_KEY", "offline-test-placeholder")

import processing
import llm
from retrieval import ArticleParser, fetch_article, grounded_claims


QUOTE = "The Atlas navigation benchmark measures robot success across forty indoor environments."
TEXT = (QUOTE + " ") * 12
TITLE = "Atlas robot navigation benchmark"


class RetrievalTests(unittest.TestCase):
    def test_passages_must_all_be_verbatim(self):
        self.assertEqual(grounded_claims([QUOTE], TEXT), [QUOTE])
        for claims in (["Invented claim about a perfect robot navigation success rate."],
                       [QUOTE, "Unsupported extra claim about benchmark performance."],
                       [], [None], ["short quote"]):
            self.assertEqual(grounded_claims(claims, TEXT), [])

    def test_parser_removes_navigation_and_scripts(self):
        parser = ArticleParser()
        parser.feed('<title>Atlas</title><nav>Menu</nav><script>bad()</script>'
                    '<article><p>Useful text</p><a href="/paper">Paper</a></article>')
        self.assertEqual(parser.title_parts, ["Atlas"])
        self.assertNotIn("Menu", parser.parts)
        self.assertNotIn("bad()", parser.parts)
        self.assertIn("Useful text", parser.parts)
        self.assertEqual(parser.links, ["/paper"])

    def response(self, status=200, headers=None, body=b""):
        response = MagicMock()
        response.__enter__.return_value = response
        response.status_code = status
        response.headers = headers or {"Content-Type": "text/html"}
        response.encoding = "utf-8"
        response.iter_content.return_value = [body]
        return response

    def test_html_retrieval(self):
        response = self.response(body=f"<title>{TITLE}</title><article>{TEXT}</article>".encode())
        with patch("retrieval.requests.get", return_value=response):
            page = fetch_article("https://openai.com/example")
        self.assertIsNone(page["error"])
        self.assertIn(QUOTE, page["text"])

    def test_redirect_to_unapproved_host_is_not_requested(self):
        response = self.response(302, {"Location": "http://127.0.0.1/private"})
        with patch("retrieval.requests.get", return_value=response) as get:
            page = fetch_article("https://openai.com/example")
        self.assertTrue(page["error"])
        self.assertEqual(get.call_count, 1)

    def test_pdf_and_short_pages_stay_unresolved(self):
        for response in (self.response(headers={"Content-Type": "application/pdf"}),
                         self.response(body=b"<p>Please enable JavaScript</p>")):
            with patch("retrieval.requests.get", return_value=response):
                page = fetch_article("https://arxiv.org/abs/2611.12345")
            self.assertTrue(page["error"])
            self.assertEqual(page["text"], "")


class PipelineEvidenceTests(unittest.TestCase):
    def run_pipeline(self, page_error=None, claims=None, method="llm", page_title=TITLE,
                     secondary=False, final_url=None):
        url = "https://techcrunch.com/example" if secondary else "https://openai.com/example"
        item = {"title": TITLE, "url": url, "content": "Search snippet only.",
                "source_role": "secondary" if secondary else "primary",
                "source_name": "TechCrunch" if secondary else "OpenAI", "published_date": "2026-11-01"}
        page = {"url": final_url or url, "text": "" if page_error else TEXT, "title": page_title,
                "links": ["https://openai.com/unrelated"] if secondary else [],
                "fetched_at": "2026-11-23T00:00:00+00:00", "error": page_error}
        analysis = {"summary": "Summary", "key_points": "- Finding", "claims": claims if claims is not None else [QUOTE],
                    "evidence_notes": "Model assessment", "suggested_status": "Likely Supported",
                    "analysis_method": method}
        with contextlib.ExitStack() as stack:
            for name, value in (("run_all_searches", [item]), ("get_topics", []),
                                ("url_exists", False), ("fetch_article", page),
                                ("analyze_topic", analysis), ("find_primary_source", None),
                                ("rewrite_query_for_primary_source", TITLE)):
                stack.enter_context(patch.object(processing, name, return_value=value))
            save = stack.enter_context(patch.object(processing, "add_topic", return_value=1))
            trace = stack.enter_context(patch.object(processing, "add_agent_steps_batch"))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            counts = processing.run_research(1)
        self.assertEqual(counts["saved"], 1)
        return save.call_args.kwargs, save.call_args.kwargs["trace_steps"]

    def test_retrieved_matching_quotes_can_be_verified(self):
        record, trace = self.run_pipeline()
        self.assertEqual(record["status"], "Verified")
        self.assertEqual(record["confidence"], "medium")
        self.assertIn(QUOTE, record["evidence"])
        self.assertTrue(any(s["step"] == "check_evidence" for s in trace))

    def test_fetch_failure_cannot_be_verified(self):
        record, _ = self.run_pipeline(page_error="Timed out")
        self.assertEqual(record["status"], "Needs Verification")
        self.assertIn("Timed out", record["evidence"])

    def test_fabricated_quote_cannot_be_verified(self):
        record, _ = self.run_pipeline(claims=["Invented claims about robot performance and accuracy."])
        self.assertEqual(record["status"], "Needs Verification")

    def test_fallback_analysis_cannot_be_verified(self):
        record, trace = self.run_pipeline(method="extractive_fallback")
        self.assertEqual(record["status"], "Needs Verification")
        self.assertIn("extractive_fallback", record["evidence"])

    def test_unrelated_outbound_link_cannot_supply_primary(self):
        record, _ = self.run_pipeline(secondary=True, page_title="Ocean temperature measurements")
        self.assertEqual(record["status"], "Needs Verification")
        self.assertIsNone(record["primary_source_url"])

    def test_unrelated_primary_page_cannot_be_verified(self):
        record, _ = self.run_pipeline(page_title="Ocean temperature measurements")
        self.assertEqual(record["status"], "Needs Verification")

    def test_redirect_to_secondary_publisher_cannot_be_verified(self):
        record, _ = self.run_pipeline(final_url="https://techcrunch.com/example")
        self.assertEqual(record["status"], "Needs Verification")
        self.assertIn("Retrieved from a primary-source domain: False", record["evidence"])


class AnalysisProvenanceTests(unittest.TestCase):
    def test_unavailable_model_is_marked_as_fallback(self):
        with patch.object(llm, "ask_llm", return_value=None):
            analysis = llm.analyze_topic(TITLE, TEXT, "OpenAI")
        self.assertEqual(analysis["analysis_method"], "extractive_fallback")
        self.assertEqual(analysis["suggested_status"], "Needs Verification")

    def test_missing_claims_are_not_invented(self):
        with patch.object(llm, "ask_llm", return_value='{"summary":"Summary", "suggested_status":"Likely Supported"}'):
            analysis = llm.analyze_topic(TITLE, TEXT, "OpenAI")
        self.assertEqual(analysis["claims"], [])
        self.assertEqual(analysis["analysis_method"], "llm")

    def test_replaced_model_summary_requires_review_even_with_matching_claim(self):
        reply = {"summary": "Too short", "claims": [QUOTE], "suggested_status": "Likely Supported"}
        with patch.object(llm, "ask_llm", return_value=llm.json.dumps(reply)):
            analysis = llm.analyze_topic(TITLE, TEXT, "OpenAI")
        self.assertEqual(analysis["suggested_status"], "Needs Verification")


if __name__ == "__main__":
    unittest.main()
