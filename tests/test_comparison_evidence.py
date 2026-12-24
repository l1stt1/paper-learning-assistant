"""Cross-paper answers retain verifiable quotes and allow an empty optional interpretation."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import test_library_features as fixtures
from library_features import comparison_page_excerpt, normalized


class ComparisonEvidenceTests(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.LibraryFeatureTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.lib = fixture.lib
        self.record = self.lib.capture_comparison({"question": "哪些文章定义了特异候选？",
                                                   "article_ids": ["paper-a", "paper-b"]})

    def test_answer_saves_chosen_pdf_passages_without_copying_quotes(self):
        def generate(schema, prompt, *args, **kwargs):
            payload = json.loads(prompt.split("<comparison_data>\n")[1].split("\n</comparison_data>")[0])
            refs = {}
            for aid in self.record["article_ids"]:
                page = next(s for s in payload["source_pages"] if s["article_id"] == aid and s["page"] == 2)
                ref = next(iter(page["passages"]))
                self.assertIn(ref, schema["properties"]["citations"]["properties"][aid]["items"]["enum"])
                refs[aid] = [ref]
            return {"summary": "Synthetic comparison", "agreements": "", "differences": "Definitions differ",
                    "boundaries": "Only the supplied pages", "hypotheses": "", "citations": refs}

        with patch.object(self.lib.model_backend, "generate", side_effect=generate):
            self.lib.ai_lock.acquire()
            self.lib.explain_comparison(self.record)
        saved = self.lib.comparison(self.record["id"])
        self.assertEqual(saved["status"], "completed", saved["error"])
        for cite in saved["answer"]["citations"]:
            self.assertEqual(cite["page"], 2)
            self.assertEqual(cite["quote"], self.lib.pages[cite["article_id"]][1].strip())
        self.assertIn("Synthetic comparison", self.lib.export_network())

    def test_citations_cannot_be_invented_or_borrowed_from_another_paper(self):
        sources = self.lib.comparison_sources(self.record)
        refs = {s["article_id"]: [next(iter(s["passages"]))] for s in sources}
        answer = {"summary": "Result", "agreements": "", "differences": "", "boundaries": "",
                  "hypotheses": "", "citations": refs}
        spaced = {k: [" " + v[0] + "\n", v[0]] for k, v in refs.items()}
        clean = self.lib.validate_comparison_answer({**answer, "citations": spaced}, self.record, sources)
        self.assertEqual(len(clean["citations"]), len(spaced))
        with self.assertRaisesRegex(ValueError, "页码"):
            self.lib.validate_comparison_answer({**answer, "summary": "见 PDF 第 999 页"}, self.record, sources)
        for bad_refs in ([], ["nonexistent"], refs["paper-b"]):
            with self.subTest(bad_refs=bad_refs), self.assertRaisesRegex(ValueError, "引文编号"):
                self.lib.validate_comparison_answer({**answer, "citations": {**refs, "paper-a": bad_refs}},
                                                    self.record, sources)
        with self.assertRaisesRegex(ValueError, "未覆盖"):
            self.lib.validate_comparison_answer({**answer, "citations": {"paper-a": refs["paper-a"]}},
                                                self.record, sources)
        with self.assertRaisesRegex(ValueError, "格式不完整"):
            self.lib.validate_comparison_answer({**answer, "summary": " "}, self.record, sources)

    def test_chinese_guide_links_question_to_late_pdf_page(self):
        self.lib.pages["paper-a"] = ["Generic PDF text without queried words."] * 15
        self.lib.content["paper-a"]["comparison"]["definition"] = {"text": "特异候选的定义", "pages": [14]}
        self.lib.content["paper-a"]["comparison"]["question"] = "Older guide text"
        lead = ("A sentence in the source article. " * 170)[:5554] + "\n"
        definition = "This definition distinguishes a class of candidates by the type of observation in the comparator."
        page = lead + definition + " Remaining evidence." * 150
        self.lib.pages["paper-a"][13] = page
        sources = self.lib.comparison_sources(self.record)
        passages = next(s["passages"] for s in sources if (s["article_id"], s["page"]) == ("paper-a", 14))
        self.assertIn(normalized(definition), normalized(" ".join(passages.values())))
        self.assertTrue(all(quote in page for quote in passages.values()))

    def test_expanded_window_preserves_late_hit_and_finishes_the_sentence(self):
        page = "Unrelated context. " * 290 + "Late relevant source. " * 600
        start = page.index("Late relevant source.") + 6
        excerpt = comparison_page_excerpt(page, page[start:start + 5600])
        self.assertTrue(excerpt.startswith("Late relevant source."))
        self.assertTrue(excerpt.rstrip().endswith("."))
        self.assertGreaterEqual(len(excerpt), 7500)

    def test_no_extractable_sources_fails_before_model_call(self):
        self.lib.pages["paper-a"] = ["", "3", " "]
        self.lib.articles["paper-a"].pop("short_title", None)
        with patch.object(self.lib.model_backend, "generate") as generate:
            self.lib.ai_lock.acquire()
            self.lib.explain_comparison(self.record)
        generate.assert_not_called()
        self.assertIn("文字层", self.lib.comparison(self.record["id"])["error"])
