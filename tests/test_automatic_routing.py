"""Test real generation paths up to the Responses HTTP boundary, without a live account."""
import io
import json
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import test_model_backend as transport
import test_model_integration as fixtures
from library_features import ANSWER_FIELDS as COMPARISON_FIELDS
from server import ANSWER_FIELDS
from study_generation import COMPARISON_KEYS


def synthetic_result(fields):
    """Choose a valid reply by the requested schema, independently of routing."""
    entry = {"source_ids": ["1.1"], "additional_pages": []}
    summary = {key: "Shared evidence" for key in COMPARISON_FIELDS}
    if "explanation" in fields:
        return "question", {**dict.fromkeys(ANSWER_FIELDS, "Explanation"), "related_concepts": []}
    if "citations" in fields:
        choices = fields["citations"]["properties"]
        refs = {aid: [field["items"]["enum"][0]] for aid, field in choices.items()}
        return "cross-question", {**summary, "citations": refs}
    if "pages" in fields:
        return "pages", {"pages": [{"material_id": "reading", "page": 1, "role": "Results", "question": "Why?",
                                    "approach": "Compare", "findings": "Evidence", "figures": "", "methods": "",
                                    "limits": "", "source_ids": ["1.1"]}]}
    if "sections" in fields:
        overview = {"question": "Why?", "logic": "Link", "approach": "Test", "findings": ["Evidence"], "limits": []}
        section = {**entry, "id": "intro", "title": "Question", "guiding_question": "How?", "rationale": "Reason",
                   "approach": "Compare", "summary": "Finding", "evidence": "Text", "questions": ["Why?"],
                   "transition": "", "caution": ""}
        return "guide", {"overview": overview, "sections": [section]}
    if "concepts" in fields:
        return "concepts", {"concepts": [{**entry, "id": "concept", "term": "Evidence", "aliases": [],
                                          "plain": "Text", "technical": "Method", "paper_context": "Results",
                                          "related": [], "boundary": ""}]}
    if "comparison" in fields:
        return "comparison", {"comparison": {key: {**entry, "text": "Evidence"} for key in COMPARISON_KEYS}}
    if "relations" in fields:
        return "relations", {"relations": [{"source": "paper-a", "target": "paper-b", "type": "method",
                                            "title": "Shared method", "explanation": "Both compare evidence",
                                            "boundary": "", "source_ids": ["1.1", "2.1"]}]}
    if "summary" in fields:
        return "summary", {**summary, "source_ids": ["1.1", "2.1"]}
    raise AssertionError(f"Unexpected output schema: {list(fields)}")


class AutomaticRoutingTests(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.ModelIntegrationTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.lib = fixture.lib
        self.lib.app_root = ROOT  # Use the real writing rules with the synthetic library.
        self.calls = []
        self.settings = {**fixture.settings, "model": "gpt-6.3-astra", "reasoning_effort": "auto",
                         "max_output_tokens": "auto"}
        self.lib.configure_model(self.settings)
        # Run the same workers synchronously to observe each saved result without polling.
        self.enterContext(patch.object(threading.Thread, "start", threading.Thread.run))
        self.enterContext(patch("model_backend.build_opener")).return_value.open.side_effect = self.respond

    def respond(self, request, timeout):
        body = json.loads(request.data)
        task, result = synthetic_result(body["text"]["format"]["schema"]["properties"])
        self.calls.append((task, body["model"], body.get("reasoning", {}).get("effort"), body.get("max_output_tokens")))
        response = transport.response(json.dumps(result))
        if body.get("stream"):
            event = json.dumps({"type": "response.completed", "response": response})
            stream = io.BytesIO(f"data: {event}\n\n".encode())
            stream.headers = {"Content-Type": "text/event-stream"}
            return stream
        return io.BytesIO(json.dumps(response).encode())

    def assert_routes(self, expected):
        self.assertEqual(self.calls, [(task, self.settings["model"], effort, limit) for task, effort, limit in expected])
        self.assertEqual(self.lib.model_backend.settings(), self.settings)

    def test_saved_depth_is_resolved_per_question_and_never_leaks(self):
        body = {"article_id": "paper-a", "page": 1, "question": "Explain evidence"}
        deep = self.lib.capture({**body, "depth": "deep"})
        plain = self.lib.capture({**body, "depth": "plain"})
        self.assertEqual(self.calls, [])
        for item, effort in ((deep, "high"), (plain, "medium")):
            self.lib.start_explanation("paper-a", item["id"])
            saved = self.lib.question("paper-a", item["id"])
            self.assertEqual(saved["status"], "completed")
            self.assertEqual(saved["request_parameters"]["reasoning_effort"], effort)
        cross = self.lib.capture_comparison({"article_ids": ["paper-a", "paper-b"], "question": "Compare", "generate": True})
        self.assertEqual(self.lib.comparison(cross["id"])["status"], "completed")
        standard = self.lib.capture({**body, "article_id": "paper-b", "generate": True})
        self.assertEqual(self.lib.question("paper-b", standard["id"])["status"], "completed")
        self.assert_routes([("question", "high", 32768), ("question", "medium", 16384),
                            ("cross-question", "high", 49152), ("question", "medium", 16384)])

    def test_study_routes_each_module_and_reuses_completed_results(self):
        papers = ["paper-a", "paper-b"]
        body = {"article_ids": papers, "cross_article_ids": papers}
        per_paper = [("pages", "medium", 16384), ("guide", "medium", 32768),
                     ("concepts", "medium", 32768), ("comparison", "medium", 32768)]
        for attempt in ("generate", "reuse"):
            with self.subTest(attempt=attempt):
                job = self.lib.study_start(body)["job"]
                self.assertEqual(job["status"], "completed", job["error"])
                self.assert_routes(per_paper * 2 + [("relations", "high", 49152), ("summary", "high", 49152)])
