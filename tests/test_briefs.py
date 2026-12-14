import json
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("OPENROUTER_API_KEY", "offline-test-placeholder")

from briefs import clean_source_text, content_handoff
from retrieval import ArticleParser
import llm
import brief_refresh


TEXT = ("The Atlas robot navigation benchmark evaluates success in forty indoor environments. "
        "The researchers report a 12 percent improvement under the stated benchmark conditions. "
        "The evaluation uses a simulator and does not establish performance on physical robots. ") * 3
TITLE = "Atlas robot navigation benchmark"


class BriefTests(unittest.TestCase):
    def test_article_body_is_preferred_over_page_chrome(self):
        parser = ArticleParser()
        parser.feed('<html><title>Atlas</title><body><div>Skip to main content</div>'
                    '<nav>Products Log in</nav><main><form>Content selection saved. Describe the issue below:</form>'
                    '<article><p>' + TEXT + '</p></article></main><footer>Subscribe now</footer></body></html>')
        self.assertEqual(parser.article_text(), TEXT.strip())
        self.assertNotIn('Products', parser.article_text())

    def test_arxiv_abstract_is_preferred(self):
        parser = ArticleParser()
        parser.feed('<main>License: CC BY 4.0 <div class="ltx_abstract"><p>' + TEXT + '</p></div>'
                    '<div>References and appendix navigation</div></main>')
        self.assertEqual(parser.article_text(), TEXT.strip())

    def test_fallback_uses_facts_and_marks_review(self):
        result = llm.extract_fallback_analysis(TITLE, 'Skip to main content. Content selection saved. Describe the issue below: ' + TEXT, 'Research lab')
        self.assertNotIn('selection saved', result['summary'])
        self.assertIn('forty indoor', result['summary'])
        self.assertIn('12 percent', result['summary'])
        self.assertIn('Review required', result['key_points'])
        self.assertEqual(result['claims'], [])

    def test_missing_text_does_not_invent_findings(self):
        result = llm.extract_fallback_analysis(TITLE, '', 'Research lab')
        self.assertIn('unavailable', result['summary'])
        self.assertNotIn('Documented announcement', result['key_points'])

    def test_model_brief_preserves_angle_and_open_questions(self):
        payload = {'summary':'The research lab evaluates robot navigation using a simulator across forty environments.',
                   'key_points':['Reported improvement: 12 percent in simulation.'],
                   'why_it_matters':'Potential inference: this may help compare navigation systems.',
                   'content_angle':'Explain what this benchmark measures and what it cannot establish.',
                   'open_questions':['Has physical robot performance been evaluated?'],
                   'claims':[TEXT.split('. ')[0]+'.'], 'suggested_status':'Likely Supported'}
        with patch.object(llm, 'ask_llm', return_value=json.dumps(payload)):
            result = llm.analyze_topic(TITLE, TEXT, 'Research lab')
        self.assertIn('Suggested angle:',result['key_points'])
        self.assertIn('Open question:',result['key_points'])
        self.assertIn('Potential inference',result['key_points'])

    def test_handoff_has_sources_evidence_and_writing_constraints(self):
        result = content_handoff({'title':TITLE,'summary':TEXT,'status':'Approved',
                                 'primary_source_url':'https://openai.com/example','evidence':'Passages not checked.'})
        for expected in ('SUMMARY','SOURCES','https://openai.com/example','Passages not checked.',
                         'Do not invent','Publication date: Not established','Editorial status: Approved'):
            self.assertIn(expected,result)

    def test_legacy_polluted_summary_is_not_handed_off_as_fact(self):
        text = content_handoff({'summary':'Skip to main content. Content selection saved. Describe the issue below:'})
        self.assertNotIn('Content selection saved',text)
        self.assertIn('Refresh the brief',text)

    def test_refresh_requires_reapproval_and_records_method(self):
        topic={'id':1,'title':TITLE,'status':'Approved','primary_source_url':'https://openai.com/example'}
        page={'url':topic['primary_source_url'],'title':TITLE,'text':TEXT,'fetched_at':'2026-11-23','error':None}
        analysis={'summary':TEXT,'key_points':'- Finding','analysis_method':'extractive_fallback','claims':[]}
        with patch.object(brief_refresh,'fetch_article',return_value=page), patch.object(brief_refresh,'analyze_topic',return_value=analysis):
            result=brief_refresh.refresh_analysis(topic)
        self.assertEqual(result['status'],'Needs Verification')
        self.assertIn('extractive_fallback',result['evidence'])

    def test_failed_retrieval_does_not_replace_existing_summary(self):
        topic={'title':TITLE,'primary_source_url':'https://openai.com/example'}
        with patch.object(brief_refresh,'fetch_article',return_value={'error':'offline'}):
            with self.assertRaises(ValueError):
                brief_refresh.refresh_analysis(topic)

    def test_refresh_rejects_primary_redirect_to_secondary_publisher(self):
        topic = {"title": TITLE, "primary_source_url": "https://openai.com/example"}
        page = {"url": "https://techcrunch.com/example", "title": TITLE, "error": None}
        with patch.object(brief_refresh, "fetch_article", return_value=page):
            with self.assertRaisesRegex(ValueError, "redirected to a non-primary publisher"):
                brief_refresh.refresh_analysis(topic)


if __name__ == '__main__':
    unittest.main()
