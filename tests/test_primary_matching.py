import unittest
from unittest.mock import patch

from search import find_primary_source, primary_title_relevance
from sources import is_allowed


class PrimarySourceMatchingTests(unittest.TestCase):
    def test_credentials_and_ports_cannot_disguise_unapproved_host(self):
        for url in ("https://openai.com:443@evil.example/story", "https://user@openai.com/story",
                    "https://openai.com:8080/story", "javascript://openai.com/story"):
            self.assertFalse(is_allowed(url))
        self.assertTrue(is_allowed("https://openai.com:443/story"))

    def candidate(self, title, url="https://openai.com/research/example"):
        return {"title": title, "url": url, "content": "Example source content"}

    def find(self, title, candidates, **kwargs):
        with patch("search.search_topic", return_value=candidates):
            return find_primary_source(title, **kwargs)

    def test_unrelated_first_result_is_not_used_as_fallback(self):
        self.assertIsNone(self.find("Robot hand grasps objects", [
            self.candidate("Ocean temperature measurements")]))

    def test_generic_research_language_is_insufficient(self):
        self.assertEqual(primary_title_relevance(
            "New AI research announcement", "Latest AI research paper"), 0)

    def test_reordered_specific_headline_matches(self):
        match = self.find("Introducing Atlas robot navigation benchmarks", [
            self.candidate("Atlas benchmarks for robot navigation")])
        self.assertIsNotNone(match)
        self.assertEqual(match["match_method"], "title_token_overlap")

    def test_model_versions_must_agree(self):
        self.assertIsNone(self.find("GPT-5 coding performance benchmarks", [
            self.candidate("GPT-4 coding performance benchmarks")]))

    def test_secondary_domain_cannot_be_primary(self):
        self.assertIsNone(self.find("Atlas robot navigation benchmarks", [
            self.candidate("Atlas robot navigation benchmarks", "https://techcrunch.com/example")]))

    def test_lookalike_domain_is_rejected(self):
        self.assertIsNone(self.find("Atlas robot navigation benchmarks", [
            self.candidate("Atlas robot navigation benchmarks", "https://notopenai.com/example")]))

    def test_retry_checks_original_story(self):
        self.assertIsNone(self.find("Ocean temperature measurements", [
            self.candidate("Ocean temperature measurements")],
            match_title="Atlas robot navigation benchmarks"))

    def test_selects_best_match_instead_of_first_result(self):
        match = self.find("Atlas robot navigation benchmarks", [
            self.candidate("Ocean temperature measurements"),
            self.candidate("Atlas robot navigation benchmarks", "https://arxiv.org/abs/2611.12345")])
        self.assertEqual(match["url"], "https://arxiv.org/abs/2611.12345")

    def test_empty_candidates_and_missing_titles(self):
        self.assertIsNone(self.find("Atlas robot navigation benchmarks", []))
        self.assertIsNone(self.find("Atlas robot navigation benchmarks", [self.candidate("")]))


if __name__ == "__main__":
    unittest.main()
