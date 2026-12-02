"""Deleting a comparison respects in-flight writes and the study reuse index."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import uuid

from synthetic_library import seed_library

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from server import Library


class ComparisonDeletionTests(unittest.TestCase):
    def setUp(self):
        self.root = ROOT / "work" / ("cd-" + uuid.uuid4().hex[:12])
        seed_library(self.root, extra_id="second-paper")
        self.ids = ["synthetic-paper", "second-paper"]
        self.lib = Library(self.root)
        self.addCleanup(lambda: self.lib.close())

    def test_running_question_cannot_be_deleted_until_worker_finishes(self):
        question = self.lib.capture_comparison({"article_ids": self.ids, "question": "First?"})
        other = self.lib.capture_comparison({"article_ids": self.ids, "question": "Second?"})
        cid = question["id"]
        self.lib.active_ai = ("comparison", cid)
        with self.assertRaisesRegex(ValueError, "正在生成"):
            self.lib.delete_comparison(cid)
        self.lib.active_ai = None
        self.lib.save_comparison({**question, "status": "failed"})
        self.assertEqual(self.lib.delete_comparison(cid), {"deleted_id": cid})
        self.assertEqual([r["id"] for r in self.lib.network_records(include_history=True)["comparisons"]], [other["id"]])
        with self.assertRaisesRegex(ValueError, "不存在"):
            self.lib.start_comparison(cid)

    def seed_summary(self):
        source = "study-test"
        cid = source + "-summary"
        scope = self.lib._study_cross_scope(self.ids, "")
        self.lib.study_network = {
            "relations": [{"id": "relation", "study_job_id": source, "source": self.ids[0], "target": self.ids[1]}],
            "comparisons": [{"id": cid, "origin": "study", "study_job_id": source, "topic_id": "",
                             "article_ids": self.ids, "status": "completed"}],
            "versions": {source: {"created_at": "2026-01-01", "article_ids": self.ids, "topic_id": "",
                                  "input_signature": "test-input", "modules": ["summary", "relations"]}},
            "current": {scope: {"summary": source, "relations": source}},
        }
        self.lib._study_write_json(self.lib.study_network_path, self.lib.study_network)
        return cid

    def test_deleting_summary_persists_without_deleting_relations_or_reusing_missing_summary(self):
        cid = self.seed_summary()
        self.lib.delete_comparison(cid)
        self.lib.close()
        self.lib = Library(self.root)
        self.assertEqual(self.lib.network_records(include_history=True)["comparisons"], [])
        self.assertEqual([r["id"] for r in self.lib.study_relations()], ["relation"])
        self.assertEqual(self.lib._study_reusable_cross(self.ids, "", "test-input"), {"relations": "study-test"})

    def test_busy_scope_and_failed_storage_preserve_summary(self):
        cid = self.seed_summary()
        before = deepcopy(self.lib.study_network)
        self.lib.study_active_job = "job-reusing-summary"
        self.lib.study_jobs[self.lib.study_active_job] = {"topic_id": "", "cross_article_ids": list(reversed(self.ids))}
        self.assertTrue(self.lib.comparisons()[0]["deletion_blocked"])
        with self.assertRaisesRegex(ValueError, "正在整理"):
            self.lib.delete_comparison(cid)
        self.lib.study_active_job = None
        with patch.object(self.lib, "_study_write_json", side_effect=OSError("disk write failed")):
            with self.assertRaises(OSError):
                self.lib.delete_comparison(cid)
        self.assertEqual(self.lib.study_network, before)
