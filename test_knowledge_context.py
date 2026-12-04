"""Regression checks for retrieval and comparison before candidate generation."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import knowledge_context as context
import pi_session_capture as capture


class KnowledgeComparisonTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.vault = self.root / "vault"
        for folder in (*context.KINDS.values(), "00-导航"):
            (self.vault / folder).mkdir(parents=True)
        (self.vault / "00-导航/知识库使用说明.md").write_text("说明", encoding="utf-8")
        self.documents = {}
        for kind, folder in context.KINDS.items():
            file = self.vault / folder / (kind + ".md")
            file.write_text("# " + kind + "\n" + "x" * 13000 + "\nFULL_BODY_END", encoding="utf-8")
            self.documents[kind] = file
        self.patches = [
            patch.object(capture, "ROOT", self.root),
            patch.object(capture, "VAULT", self.vault),
        ]
        for item in self.patches:
            item.start()
        self.notes = context.catalog(self.vault, self.root / "excluded")
        self.selected = context.read_selected(self.vault, self.notes, [note["id"] for note in self.notes])

    def tearDown(self):
        for item in self.patches:
            item.stop()
        self.temp.cleanup()

    def test_four_categories_and_full_body(self):
        self.assertEqual({note["kind"] for note in self.notes}, set(context.KINDS))
        self.assertTrue(all(note["content"].endswith("FULL_BODY_END") for note in self.selected))
        with self.assertRaises(ValueError):
            context.read_selected(self.vault, self.notes, [999])

    def test_requires_complete_valid_comparisons(self):
        data = {"knowledge": ["one"], "comparisons": []}
        with self.assertRaises(ValueError):
            context.validate_comparisons(data, self.selected)
        data["comparisons"] = [{"kind": "knowledge", "index": 1, "decision": "conflict",
                                "related_ids": [999], "reason": "different"}]
        with self.assertRaises(ValueError):
            context.validate_comparisons(data, self.selected)

    def test_generation_reads_body_skips_duplicate_and_keeps_other_decisions(self):
        note_id = self.selected[0]["id"]
        data = {
            "preferences": [{"scope": "recurring_behavior", "topic": "沟通",
                             "contexts": ["通用"], "statement": "按证据解释",
                             "applicability": "所有任务", "uncertainty": "已表达",
                             "evidence": [{"quote": "以后请按证据解释", "source_id": "u1"}]}],
            "ideas": [{"scope": "independent_initiative", "objective": "个人整理能力",
                       "next_step": "验证原型", "statement": "个人整理能力原型",
                       "evidence": [{"quote": "以后请按证据解释", "source_id": "u1"}]}],
            "projects": ["## 问题\n4. **来源**：会话 u1"],
            "knowledge": ["## 重复\n- **来源**：u1", "## 新主题\n- **来源**：u1"],
            "comparisons": [],
        }
        for kind, decisions in (("preferences", ["supplement"]), ("ideas", ["new"]),
                                ("projects", ["conflict"]), ("knowledge", ["duplicate", "new"])):
            for number, decision in enumerate(decisions, 1):
                data["comparisons"].append({"kind": kind, "index": number, "decision": decision,
                    "related_ids": [] if decision == "new" else [note_id], "reason": "具体对比依据"})
        prompts = []

        def model(args, **kwargs):
            prompts.append(Path(args[-1][1:]).read_text(encoding="utf-8"))
            result = {"note_ids": [note["id"] for note in self.notes]} if len(prompts) == 1 else data
            return SimpleNamespace(returncode=0, stdout=json.dumps(result, ensure_ascii=False), stderr="")

        message = {"id": "u1", "role": "user", "text": "以后请按证据解释", "offset": 0}
        with patch.object(capture.subprocess, "run", side_effect=model):
            output = capture.analyze("pi", "test", [], [message], 1, 1, "test")
        self.assertEqual(len(prompts), 2)
        self.assertIn("FULL_BODY_END", prompts[1])
        self.assertEqual(len(output["knowledge"]), 1)
        self.assertNotIn("## 重复", output["knowledge"][0])
        self.assertIn("补充", output["preferences"][0])
        self.assertIn("相关笔记 [[", output["preferences"][0])
        self.assertIn("冲突", output["projects"][0])
        self.assertIn("新内容", output["ideas"][0])

    def test_retrieval_failure_preserves_session_watermark(self):
        state = self.root / "state.json"
        original = '{"baseline_at":"2026-11-16T09:00:00+08:00","session_files":[]}'
        state.write_text(original, encoding="utf-8")
        sessions = self.root / "sessions"
        sessions.mkdir()
        record = {"type": "message", "id": "u1", "timestamp": "2026-11-23T02:00:00Z",
                  "message": {"role": "user", "content": [{"type": "text", "text": "新增消息"}]}}
        (sessions / "test.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
        with patch.object(capture, "STATE", state), patch.object(capture, "SESSIONS", sessions), patch.object(
            capture, "CODEX_SESSIONS", self.root / "codex"
        ), patch.object(capture, "MARKDOWN_INBOX", self.root / "inbox"), patch.object(
            capture.shutil, "which", return_value="pi"
        ), patch.object(capture, "retrieve_knowledge", side_effect=RuntimeError("retrieval failed")):
            with self.assertRaises(RuntimeError):
                capture._run_capture()
        self.assertEqual(state.read_text(encoding="utf-8"), original)

    def test_web_queue_uses_same_comparison_and_skips_duplicate(self):
        import sync_pi_rules as sync

        note_id = self.notes[0]["id"]
        calls = []
        candidate = {"title": "沟通", "category": "沟通", "statement": "按证据解释",
                     "scope": "通用", "exceptions": "无", "confidence": "high",
                     "basis": "明确表达", "source_message_ids": [1],
                     "evidence_quotes": ["以后请按证据解释"]}

        def model(args, **kwargs):
            calls.append(args)
            value = {"note_ids": [note_id]} if len(calls) == 1 else {
                "candidates": [candidate], "comparisons": [
                    {"kind": "preferences", "index": 1, "decision": "duplicate",
                     "related_ids": [note_id], "reason": "现有正文已覆盖"}]}
            return SimpleNamespace(returncode=0, stdout=json.dumps(value, ensure_ascii=False), stderr="")

        messages = [{"message_id": 1, "role": "user", "text": "以后请按证据解释"}]
        rows = [{"id": 1, "updated_at_utc": "2026-11-23T00:00:00Z"}]
        with patch.object(sync, "STATE_FILE", self.root / "rules.json"), patch.object(
            sync, "REVIEW_QUEUE_FILE", self.root / "queue.json"
        ), patch.object(sync, "ANALYSIS_LOCK_FILE", self.root / "lock"), patch.object(
            sync, "read_incremental_messages", return_value=(messages, rows)
        ), patch.object(sync, "analysis_lock_active", return_value=False), patch.object(
            sync, "acquire_analysis_lock", return_value=True
        ), patch.object(sync.shutil, "which", return_value="pi"), patch.object(
            sync.subprocess, "run", side_effect=model
        ):
            result = sync.run_daily_analysis(force=True)
            self.assertEqual(result["added"], 0)
            self.assertEqual(len(calls), 2)
            self.assertEqual(sync.load_review_queue()["items"], [])

    def test_related_note_edit_invalidates_analysis_cache(self):
        counter = []
        note_id = self.notes[0]["id"]

        def model(args, **kwargs):
            text = Path(args[-1][1:]).read_text(encoding="utf-8")
            counter.append(text)
            result = {"note_ids": [note_id]} if '"note_ids"' in text[:500] else {
                "preferences": [], "ideas": [], "projects": [], "knowledge": [], "comparisons": []}
            return SimpleNamespace(returncode=0, stdout=json.dumps(result), stderr="")

        with patch.object(capture.subprocess, "run", side_effect=model):
            capture.analyze("pi", "test", [], [], 1, 1, "")
            capture.analyze("pi", "test", [], [], 1, 1, "")
            self.assertEqual(len(counter), 2)
            path = self.vault / self.notes[0]["path"]
            path.write_text(path.read_text(encoding="utf-8") + "\nchanged", encoding="utf-8")
            capture.analyze("pi", "test", [], [], 1, 1, "")
            self.assertEqual(len(counter), 3)
            self.assertIn("changed", counter[-1])


if __name__ == "__main__":
    unittest.main()
