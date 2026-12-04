"""Regression checks for scheduled runs without a console and daily skip behavior."""
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import sync_pi_rules as rules
import pi_session_capture as capture


class DailyStartupTests(unittest.TestCase):
    def test_publication_uses_obsidian_mcp_single_entry_in_pi_and_codex_agents(self):
        body="1. 核心规则：先核实，再修改。"
        state={'published_hash': 'abc123', 'published_at': 'now'}
        pi_block=rules.build_global_block(body,state)
        self.assertIn("Obsidian 单一入口",pi_block)
        self.assertIn("INDEX.md",pi_block)
        self.assertIn("~/Documents/Obsidian Vault",pi_block)
        self.assertIn("%USERPROFILE%\\Documents\\Obsidian Vault",pi_block)
        self.assertIn("按 `INDEX.md` 给出的相对路径读取对应单篇笔记",pi_block)
        self.assertNotIn("C:/Users/",pi_block)
        self.assertNotIn("C:\\Users\\",pi_block)
        self.assertNotIn("ruijie",pi_block)
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); agents=root/'AGENTS.md'; prefs=root/'PERSONAL_PREFERENCES.md'
            with patch.object(rules,'CODEX_AGENTS',agents), patch.object(rules,'CODEX_PREFERENCES',prefs):
                outputs=rules.codex_publication(body,state)
                for path, content in outputs.items():
                    path.parent.mkdir(parents=True,exist_ok=True); path.write_text(content,encoding='utf-8')
                agent_text=agents.read_text(encoding='utf-8')
                self.assertIn("Obsidian 单一入口",agent_text)
                self.assertIn("INDEX.md",agent_text)
                self.assertIn("~/Documents/Obsidian Vault",agent_text)
                self.assertNotIn("C:/Users/",agent_text)
                self.assertNotIn("C:\\Users\\",agent_text)
                self.assertNotIn("ruijie",agent_text)
                self.assertTrue(prefs.read_text(encoding='utf-8').endswith(body+'\n'))
                self.assertEqual(rules.codex_publication_status({'snapshot':body,**state}),(True,'✓ Codex 个人偏好正文与入口已同步。'))

    def test_headless_import_and_logging(self):
        with tempfile.TemporaryDirectory() as temp:
            log = Path(temp) / 'headless.log'
            code = (
                'import sys; sys.stdout=None; sys.stderr=None; '
                'import sync_pi_rules as r; from pathlib import Path; '
                f'r.WATCH_LOG_FILE=Path({str(log)!r}); '
                'r.watch_log("headless ok"); r.watch_log("headless error",error=True)'
            )
            process = subprocess.run([sys.executable, '-c', code], cwd=rules.ROOT,
                                     capture_output=True, timeout=15)
            self.assertEqual(process.returncode, 0, process.stderr)
            self.assertIn('headless ok', log.read_text(encoding='utf-8'))
            self.assertIn('headless error', log.read_text(encoding='utf-8'))

    def test_completed_capture_skips_llm_but_applies_approvals(self):
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp) / 'state.json'
            state.write_text(json.dumps({'last_full_batch_completed_at':
                datetime.now().astimezone().isoformat()}), encoding='utf-8')
            events = []
            import knowkeep_oss.config as oss_cfg
            import run_oss_capture as oss_runner
            with patch.object(oss_cfg, 'STATE_PATH', state), \
                 patch.object(oss_runner, 'run_daily_oss_capture') as run, \
                 patch.object(oss_runner, 'apply_approved_oss_candidates', side_effect=lambda *_: events.append('apply_oss')), \
                 patch.object(rules, 'apply_approved_notes', side_effect=AssertionError('legacy archive called')), \
                 patch.object(rules, 'sync_codex_published', side_effect=AssertionError('rules sync called')), \
                 patch.object(rules, 'cmd_check', side_effect=AssertionError('rules check called')), \
                 patch.object(rules, 'maybe_run_daily_analysis', side_effect=AssertionError('legacy analysis called')), \
                 patch.object(rules, 'notification_pending', return_value=False), \
                 patch.object(rules, 'watch_log', side_effect=lambda msg: events.append(msg)):
                self.assertEqual(rules.daily_check_once(), 0)
            run.assert_not_called()
            self.assertNotIn('apply', events)
            self.assertIn('apply_oss', events)

    def test_missing_vault_rules_is_treated_as_fixed_inline_rules(self):
        with patch.object(rules, "VAULT_RULES", Path("missing-Pi协作规则.md")), \
             patch.object(rules, "global_region_status", return_value=(True, "ok")), \
             patch.object(rules, "load_review_queue", return_value={"items": []}), \
             patch.object(rules, "capture_pending_notes", return_value=[]):
            self.assertEqual(rules.cmd_check(), 0)
            self.assertFalse(rules.notification_pending())


if __name__ == '__main__':
    unittest.main()
