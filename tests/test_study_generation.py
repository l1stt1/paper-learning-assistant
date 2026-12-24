"""Check source fidelity, stable learning IDs, and safe continuation of model work."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

import fitz

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import study_generation as generation
from model_backend import ModelBackend


class GenerationTests(unittest.TestCase):
    def setUp(self):
        self.run = ROOT / "work" / "validation" / ("generation-" + uuid.uuid4().hex)
        self.run.mkdir(parents=True)
        self.lib = SimpleNamespace(codex="model-cli", ai_available=True, lock=threading.RLock(), ai_lock=threading.Lock(), active_ai=None)
        self.lib.model_backend = ModelBackend(self.run / "learning", lambda: self.lib.codex)
        self.text = "The independent evaluation measured recognition of previously unseen antigens."

    def test_packaged_writing_rules_are_checked_before_model_work(self):
        lib = SimpleNamespace(app_root=self.run, root=self.run / "profile", content={"paper": {}},
                              articles={"paper": {"pages": 1}})
        with patch.object(generation, "read_materials") as read, patch.object(generation, "model_json") as model:
            with self.assertRaises(FileNotFoundError):
                generation.generate_article(lib, "paper", [], self.run / "missing-rules", lambda *a: None,
                                            lambda *a: None, lambda: False)
            read.assert_not_called()
            model.assert_not_called()
        lib.app_root = ROOT
        pages = [{"page": 1, "primary": True, "text": self.text}]
        with patch.object(generation, "source_pages", return_value=pages), \
             patch.object(generation, "read_materials", return_value=[]), \
             patch.object(generation, "model_json", side_effect=RuntimeError("guide reached")) as model:
            with self.assertRaisesRegex(RuntimeError, "guide reached"):
                generation.generate_article(lib, "paper", [], self.run / "valid-rules", lambda *a: None,
                                            lambda *a: None, lambda: False)
            self.assertIn("文章导读写作要求", model.call_args.args[4])

    def test_reading_requires_every_page_and_exact_excerpts(self):
        batch = [{"material_id": "reading", "page": 1, "text": self.text * 2}]
        value = {"pages": [{"material_id": "reading", "page": 1, "quotes": [self.text]}]}
        generation.validate_reading(value, batch)
        value["pages"][0]["quotes"] = ["The model confirmed clinical therapeutic benefit."]
        with self.assertRaises(ValueError):
            generation.validate_reading(value, batch)
        with self.assertRaises(ValueError):
            generation.validate_reading({"pages": []}, batch)

    def test_short_redundant_excerpt_does_not_discard_valid_page_evidence(self):
        batch = [{"material_id": "reading", "page": 1, "text": self.text * 2}]
        note = {"material_id": "reading", "page": 1, "quotes": ["The", self.text]}
        generation.validate_reading({"pages": [note]}, batch)
        self.assertEqual(note["quotes"], [self.text])
        note["quotes"] = ["The"]
        with self.assertRaises(ValueError):
            generation.validate_reading({"pages": [note]}, batch)

    def page_note(self, number, **changes):
        note = {field: "Recorded from image" for field in generation.PAGE_NOTE["properties"]
                if field != "quotes"}
        note.update(material_id="reading", page=number, source_ids=[])
        return {**note, **changes}

    def test_figure_with_only_publisher_notice_recovers_the_saved_batch_offline(self):
        notice = ("Available under a license\nThe author has granted a license to display the preprint in perpetuity.\n\n"
                  "The copyright holder for this preprint has retained all rights.")
        batch = [{"material_id": "reading", "page": 7, "text": self.text * 2 + "\n\n" + notice},
                 {"material_id": "reading", "page": 8, "text": "8\n\n492\n\n" + notice}]
        shown, lookup = generation.indexed_pages(batch)
        self.assertEqual(shown[1]["passages"], {})
        self.assertEqual(shown[0]["passages"], {"1.1": self.text * 2})
        raw = {"pages": [self.page_note(7, source_ids=[" 1.1 "]), self.page_note(8)]}
        prior = self.run / "calls/reading-002-saved/response.json"
        generation.save(prior, raw)
        self.lib.ai_available = False
        with patch.object(self.lib.model_backend, "generate") as request:
            result = generation.model_json(self.lib, self.run, "reading-002", generation.READ_SCHEMA, "", [],
                                           lambda: False, lambda value: generation.validate_reading(value, batch),
                                           response_schema=generation.READ_RESPONSE,
                                           decode=lambda value: generation.decode_reading(value, lookup))
        request.assert_not_called()
        self.assertEqual(generation.read(prior), raw)
        self.assertEqual(generation.read(self.run / "reading-002.json"), result)
        self.assertEqual(result["pages"][1]["quotes"], [])
        self.assertEqual(result["pages"][1]["figures"], "Recorded from image")
        self.assertEqual(result["pages"][0]["quotes"], [self.text * 2])

    def test_omitted_page_sources_use_only_same_material_and_never_fix_wrong_ids(self):
        batch = [{"material_id": "reading", "page": 2, "text": self.text * 13},
                 {"material_id": "extra", "page": 2, "text": "Separate material only. " * 6}]
        _, lookup = generation.indexed_pages(batch)
        raw = {"pages": [self.page_note(2), self.page_note(2, material_id="extra")]}
        decoded = generation.decode_reading(copy.deepcopy(raw), lookup)
        generation.validate_reading(decoded, batch)
        for note, source in zip(decoded["pages"], batch):
            self.assertTrue(note["quotes"])
            self.assertTrue(all(quote in source["text"] for quote in note["quotes"]))
        for wrong in ("3.1", "2.1"):
            raw["pages"][0]["source_ids"] = [wrong]
            with self.assertRaises(ValueError):
                generation.decode_reading(copy.deepcopy(raw), lookup)
        with self.assertRaisesRegex(ValueError, "未覆盖"):
            generation.validate_reading({"pages": decoded["pages"][:1]}, batch)

    def test_item_evidence_still_requires_a_selected_main_text_passage(self):
        _, lookup = generation.indexed_pages([{"primary": True, "page": 1, "text": self.text}])
        concept = {"id": "one", "source_ids": [], "additional_pages": [1]}
        value = generation.decode_module({"concepts": [concept]}, "concepts", lookup)
        with self.assertRaisesRegex(ValueError, "每个条目"):
            generation.validate_checks(value["evidence_checks"], value["concepts"], {1: self.text})

    def test_notice_is_not_evidence_or_a_reason_to_discard_adjacent_text(self):
        notice = "The copyright holder for this preprint has retained all rights."
        page = self.text + "\n" + notice
        shown, _ = generation.indexed_pages([{"text": page}])
        self.assertEqual(shown[0]["passages"], {"1.1": self.text})
        with self.assertRaisesRegex(ValueError, "摘录"):
            generation.validate_checks([{"id": "item", "page": 1, "quote": notice}],
                                       [{"id": "item", "pages": [1]}], {1: page})
        with self.assertRaisesRegex(ValueError, "摘录"):
            generation.validate_refs([{"article_id": "a", "page": 1, "quote": notice}], ["a"], {("a", 1): page})

    def test_recover_stale_checkpoint_from_valid_response_before_rendering_or_calling(self):
        schema = generation.obj(answer=generation.S)
        generation.save(self.run / "guide.json", {"answer": "invalid"})
        generation.save(self.run / "calls/guide-new/response.json", {"answer": "usable"})
        def check(result):
            if result["answer"] != "usable":
                raise ValueError("obsolete")
        self.lib.ai_available = False
        result = generation.model_json(self.lib, self.run, "guide", schema, "",
                                       lambda: self.fail("Unexpected render"), lambda: False, check)
        self.assertEqual(result, {"answer": "usable"})
        self.assertEqual(generation.read(self.run / "guide.json"), result)

    def test_id_preservation_and_personal_namespace(self):
        old = [{"id": "existing"}]
        with self.assertRaisesRegex(ValueError, "既有ID"):
            generation.check_items([{"id": "changed", "pages": [1]}], old, 1, "章节")
        with self.assertRaisesRegex(ValueError, "ID重复或无效"):
            generation.check_items([{"id": "custom-personal", "pages": [1]}], [], 1, "概念")
        with self.assertRaises(ValueError):
            generation.check_items([{"id": "existing", "pages": [2]}], old, 1, "章节")

    def test_pdf_word_wrap_hyphen_is_not_a_changed_quote(self):
        self.assertTrue(generation.check_quote("embedding to a vector of all zeroes", "embedding to a vec-tor of all zeroes"))
        self.assertFalse(generation.check_quote("the difference is -0.5 between groups", "the difference is 0.5 between groups"))

    def test_exact_passage_ending_at_a_hyphenated_line_break_remains_verifiable(self):
        prefix = "This paragraph precedes the ad-\n"
        text = "Background information " * 15 + prefix + "justed values " + "in these samples " * 15
        page = {"material_id": "reading", "page": 3, "text": text, "primary": True}
        _, lookup = generation.indexed_pages([page])
        first = lookup["1.1"][1]
        self.assertTrue(first.endswith("ad-"))
        self.assertTrue(generation.check_quote(first, text))
        self.assertFalse(generation.check_quote(first.replace("precedes", "follows"), text))
        value = {"pages": [{"material_id": "reading", "page": 3, "source_ids": []}]}
        generation.validate_reading(generation.decode_reading(value, lookup), [page])
        self.assertIn(first, value["pages"][0]["quotes"])

    def test_each_learning_item_requires_its_own_source(self):
        items = [{"id": "one", "pages": [1]}, {"id": "two", "pages": [2]}]
        checks = [{"id": "one", "page": 1, "quote": self.text}]
        with self.assertRaisesRegex(ValueError, "每个条目"):
            generation.validate_checks(checks, items, {1: self.text, 2: self.text})
        checks.append({"id": "two", "page": 1, "quote": self.text})
        with self.assertRaises(ValueError):
            generation.validate_checks(checks, items, {1: self.text, 2: self.text})

    def test_item_owns_its_evidence_and_preserves_extra_navigation_pages(self):
        pages = [{"primary": True, "page": 2, "text": self.text}, {"primary": True, "page": 3, "text": "3"}]
        displayed, lookup = generation.indexed_pages(pages)
        self.assertEqual(displayed[1]["passages"], {})
        self.assertEqual(displayed[1]["unindexed_text"], ["3"])
        concept = {"id": "blue-circle", "source_ids": list(displayed[0]["passages"]), "additional_pages": [2, 1]}
        result = generation.decode_module({"concepts": [concept]}, "concepts", lookup)
        self.assertEqual(result["evidence_checks"], [{"id": "blue-circle", "page": 2, "quote": self.text}])
        self.assertEqual(concept["pages"], [2, 1])

    def test_wrong_article_or_material_cannot_supply_a_passage(self):
        pages = [{"material_id": "reading", "article_id": "a", "page": 1, "text": self.text},
                 {"material_id": "supplement", "article_id": "b", "page": 1, "text": self.text}]
        _, lookup = generation.indexed_pages(pages)
        with self.assertRaisesRegex(ValueError, "其他材料"):
            generation.decode_reading({"pages": [{"material_id": "reading", "page": 1, "source_ids": ["2.1"]}]}, lookup)
        decoded = generation.decode_cross({"source_ids": ["1.1"]}, "summary", lookup)
        with self.assertRaisesRegex(ValueError, "所有指定文章"):
            generation.validate_refs(decoded["citations"], ["a", "b"], {("a", 1): self.text, ("b", 1): self.text})

    def test_cross_citations_cannot_escape_selected_articles(self):
        refs = [{"article_id": "paper-a", "page": 1, "quote": self.text}]
        sources = {("paper-a", 1): self.text, ("paper-b", 1): self.text}
        with self.assertRaisesRegex(ValueError, "所有指定文章"):
            generation.validate_refs(refs, ["paper-a", "paper-b"], sources)
        refs.append({"article_id": "paper-b", "page": 1, "quote": self.text})
        generation.validate_refs(refs, ["paper-a", "paper-b"], sources)

    def cross_library(self):
        articles, content = {}, {}
        for aid in ("paper-a", "paper-b"):
            with fitz.open() as pdf:
                pdf.new_page().insert_text((72, 72), self.text)
                (self.run / (aid + ".pdf")).write_bytes(pdf.tobytes())
            articles[aid] = {"title": aid, "pdf": aid + ".pdf", "pages": 1}
            content[aid] = {"overview": {}, "sections": [{"id": aid, "title": "A question", "pages": [1]}],
                            "comparison": {key: {"text": "Study evidence", "pages": [1]} for key in generation.COMPARISON_KEYS}}
        return SimpleNamespace(root=self.run, articles=articles, content=content, pages={aid: ["stale cached text"] for aid in articles},
                               check_reference=lambda aid, page: None, extract_page_text=lambda page: page.get_text())

    def test_cross_fingerprint_is_order_independent_and_reads_current_primary_pdf(self):
        lib = self.cross_library()
        first, source_text, identity = generation.cross_inputs(lib, ["paper-b", "paper-a"])
        self.assertEqual([row["article_id"] for row in first], ["paper-a", "paper-b"])
        self.assertIn("independent evaluation", source_text["paper-a", 1])
        self.assertNotIn("stale cached", source_text["paper-a", 1])
        self.assertEqual(identity, generation.cross_inputs(lib, ["paper-a", "paper-b"])[2])
        with fitz.open() as pdf:
            pdf.new_page().insert_text((72, 72), "Revised evidence uses a different evaluation cohort.")
            (self.run / "paper-a.pdf").write_bytes(pdf.tobytes())
        _, revised_text, changed = generation.cross_inputs(lib, ["paper-a", "paper-b"])
        self.assertNotEqual(identity, changed)
        self.assertIn("Revised evidence", revised_text["paper-a", 1])

    def test_old_guide_can_use_remaining_linked_pages(self):
        lib = self.cross_library()
        content = lib.content["paper-a"]
        del content["sections"][0]["pages"]
        content["comparison"]["definition"].pop("pages")
        content["comparison"]["description"] = "Legacy note"
        _, sources, _ = generation.cross_inputs(lib, ["paper-a", "paper-b"])
        self.assertIn(("paper-a", 1), sources)
        for row in content["comparison"].values():
            if isinstance(row, dict):
                row.pop("pages", None)
        published = []
        with self.assertRaisesRegex(ValueError, "paper-a.*缺少来源页码"):
            generation.generate_cross(lib, ["paper-a", "paper-b"], self.run / "sparse", lambda *args: None,
                                      lambda module, value: published.append(value), lambda: False)
        self.assertEqual(published, [{"relations": []}])

    def test_paper_without_citable_text_does_not_block_other_relations(self):
        lib = self.cross_library()
        with fitz.open() as pdf:
            pdf.new_page().insert_text((72, 72), "3")
            (self.run / "paper-c.pdf").write_bytes(pdf.tobytes())
        lib.articles["paper-c"] = {"title": "third paper", "pdf": "paper-c.pdf", "pages": 1}
        lib.content["paper-c"] = copy.deepcopy(lib.content["paper-b"])
        refs = [{"article_id": aid, "page": 1, "quote": self.text} for aid in ("paper-a", "paper-b")]
        result = {"relations": [{"source": "paper-a", "target": "paper-b", "type": "method", "title": "Shared method",
                                 "explanation": "Same protocol", "boundary": "", "evidence": refs}]}
        published = []
        with patch("study_generation.model_json", return_value=result) as call, self.assertRaisesRegex(ValueError, "third paper"):
            generation.generate_cross(lib, list(lib.articles), self.run / "partially-citable", lambda *args: None,
                                      lambda module, value: published.append(value), lambda: False)
        self.assertEqual(published, [result])
        self.assertEqual(call.call_count, 1)
        opts = call.call_args.kwargs["response_schema"]["properties"]["relations"]["items"]["properties"]
        self.assertEqual(opts["source"]["enum"], ["paper-a", "paper-b"])

    def test_cross_generator_only_calls_missing_module_and_rejects_input_race(self):
        lib = self.cross_library()
        identity = generation.cross_inputs(lib, ["paper-a", "paper-b"])[2]
        signature = hashlib.sha256(json.dumps(identity, sort_keys=True).encode("utf-8")).hexdigest()
        summary = {**{key: "An answer" for key in ("summary", "agreements", "differences", "boundaries", "hypotheses")},
                   "citations": [{"article_id": aid, "page": 1, "quote": self.text} for aid in ("paper-a", "paper-b")]}
        published = []
        with patch("study_generation.model_json", return_value=summary) as model:
            generation.generate_cross(lib, ["paper-b", "paper-a"], self.run / "cross", lambda *args: None,
                                      lambda module, result: published.append((module, result)), lambda: False,
                                      modules=["summary"], expected_signature=signature)
        self.assertEqual(model.call_count, 1)
        self.assertEqual(model.call_args.args[2], "summary")
        self.assertEqual([module for module, _ in published], ["summary"])
        lib.content["paper-a"]["overview"]["question"] = "Changed between scheduling and generation"
        with patch("study_generation.model_json") as model:
            with self.assertRaisesRegex(ValueError, "生成前已变化"):
                generation.generate_cross(lib, ["paper-a", "paper-b"], self.run / "race", lambda *args: None,
                                          lambda *args: self.fail("Changed input must not publish"), lambda: False,
                                          expected_signature=signature)
        model.assert_not_called()

    def test_validated_checkpoint_prevents_repeated_model_request(self):
        schema = generation.obj(answer=generation.S)
        calls = []
        def cli(command, **kwargs):
            calls.append(command)
            Path(command[command.index("--output-last-message") + 1]).write_text('{"answer":"ok"}', encoding="utf-8")
            return SimpleNamespace(returncode=0)
        with patch("model_backend.subprocess.run", side_effect=cli):
            first = generation.model_json(self.lib, self.run, "guide", schema, "prompt", [], lambda: False, lambda x: None)
            second = generation.model_json(self.lib, self.run, "guide", schema, "prompt", [], lambda: False, lambda x: None)
        self.assertEqual(first, second)
        self.assertEqual(len(calls), 1)
        self.assertFalse(self.lib.ai_lock.locked())
        self.assertIsNone(self.lib.active_ai)

    def test_failed_checkpoint_save_does_not_hold_ai_lock(self):
        with patch.object(self.lib.model_backend, "generate", return_value={"answer": "ok"}), patch("study_generation.save", side_effect=OSError("storage unavailable")):
            with self.assertRaises(OSError):
                generation.model_json(self.lib, self.run, "guide", generation.obj(answer=generation.S), "prompt", [], lambda: False, lambda x: None)
        self.assertFalse(self.lib.ai_lock.locked())
        self.assertIsNone(self.lib.active_ai)

    def test_stop_before_request_does_not_call_cli(self):
        with patch.object(self.lib.model_backend, "generate") as cli:
            with self.assertRaises(generation.StudyStopped):
                generation.model_json(self.lib, self.run, "guide", generation.obj(answer=generation.S), "prompt", [], lambda: True, lambda x: None)
        cli.assert_not_called()

    def test_reject_bad_schema_and_bool_page(self):
        with self.assertRaises(ValueError):
            generation.validate_schema({"page": True}, generation.obj(page=generation.N))
        with self.assertRaises(ValueError):
            generation.validate_schema({"page": 1, "personal_note": "private"}, generation.obj(page=generation.N))


if __name__ == "__main__":
    unittest.main()
