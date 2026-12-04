import tempfile, json
import unittest
from pathlib import Path
from unittest.mock import patch
from knowkeep_oss.extractor import consolidate, extract_session, compare_existing
from knowkeep_oss.schemas import Evidence, MemoryItem, Session
from knowkeep_oss.session_loader import load_sqlite,load_jsonl
from knowkeep_oss.vault_store import VaultIndex, clean_body, parse_markdown, render_candidate, update_vault_index, write_weekly_project_items, list_known_projects


class PipelineTests(unittest.TestCase):
    def test_known_projects_and_prompts_include_dynamic_list(self):
        from knowkeep_oss import model_adapter
        with tempfile.TemporaryDirectory() as temp:
            vault=Path(temp); root=vault/"03-项目"
            (root/"项目上下文"/"AI工作流引擎").mkdir(parents=True)
            (root/"项目上下文"/"AI工作流引擎"/"项目上下文.md").write_text("# context",encoding="utf-8")
            (root/"AI工作流引擎").mkdir()
            (root/"Hyperscan学习").mkdir()
            (root/"Hyperscan学习"/"周报.md").write_text("# weekly",encoding="utf-8")
            (root/"空目录").mkdir()
            (root/"DLP终端").mkdir()
            (root/"DLP终端"/"周报.md").write_text("# weekly",encoding="utf-8")
            self.assertEqual(list_known_projects(vault),["AI工作流引擎","DLP终端","Hyperscan学习"])
            session=Session(session_id="s",title="x",origin="Codex",messages=[Evidence(message_id="e")])
            prompt=model_adapter._build_session_prompt(session,known_projects=list_known_projects(vault))
            self.assertIn("AI工作流引擎、DLP终端、Hyperscan学习",prompt)
            first=MemoryItem(kind="project",title="same retry",project="DLP终端",body="retry 429")
            second=MemoryItem(kind="project",title="same retry",project="DLP终端",body="retry 429")
            captured=[]
            def fake(prompt,model,**kwargs):
                captured.append((prompt,kwargs.get("system_prompt","")))
                return ({"items":[]},"pi")
            with patch.object(model_adapter,"pi_available",return_value=True),patch.object(model_adapter,"_call_model_json",side_effect=fake):
                model_adapter.reduce_with_pi([first,second],no_cache=True,known_projects=["DLP终端"])
            self.assertIn("动态已知标准项目清单：DLP终端",captured[0][0])
            self.assertIn("动态已知标准项目清单：DLP终端",captured[0][1])

    def test_project_alias_is_aligned_to_known_standard_project(self):
        from knowkeep_oss import model_adapter
        with tempfile.TemporaryDirectory() as temp:
            vault=Path(temp); (vault/"INDEX.md").write_text("项目：AI工作流引擎",encoding="utf-8")
            project_dir=vault/"03-项目"/"AI工作流引擎"; project_dir.mkdir(parents=True)
            (project_dir/"项目周报-2026-W48.md").write_text("# AI工作流引擎",encoding="utf-8")
            item=MemoryItem(kind="project",title="BOM污染修复",project="ai-workflow",progress="已修复")
            with patch.object(model_adapter,"pi_available",return_value=True),patch.object(model_adapter,"_call_model_json",return_value=({"items":[{
                "idx":0,"action":"ADD","target_note":"","reason":"仓库名对应标准项目","aligned_project":"AI工作流引擎",
                "project_uncertain":False,"candidate_projects":[]} ]},"pi")):
                result=model_adapter.compare_with_llm([item],vault,no_cache=True,known_projects=["AI工作流引擎"])
            self.assertEqual(result[0].project,"AI工作流引擎")
            self.assertFalse(result[0].needs_project_review)

    def test_uncertain_project_goes_to_review_then_approved_weekly_report(self):
        import run_oss_capture as runner
        from knowkeep_oss import model_adapter
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); vault=root/"vault"; vault.mkdir()
            (vault/"INDEX.md").write_text("# index\n- AI工作流引擎",encoding="utf-8")
            known=vault/"03-项目"/"AI工作流引擎"; known.mkdir(parents=True)
            (known/"项目周报.md").write_text("# existing",encoding="utf-8")
            sessions=root/"sessions"; sessions.mkdir(); (sessions/"one.jsonl").write_text("{}\n",encoding="utf-8")
            item=MemoryItem(kind="project",title="工作流构建修复",slug_title="工作流构建修复",project="workflow-builder",
                description="修复构建路由。",final_solution="统一路由。",progress="验证通过。",
                evidence=[Evidence(message_id="e1",timestamp="2026-11-25T10:00:00+08:00")])
            uncertain={"items":[{"idx":0,"action":"ADD","target_note":"","reason":"名称相近但无法定性",
                "aligned_project":"","project_uncertain":True,"candidate_projects":["AI工作流引擎"]}]}
            session=Session(session_id="s",title="x",origin="Codex",messages=[Evidence(message_id="e")])
            with patch("knowkeep_oss.session_loader.load_jsonl",return_value=[session]), \
                 patch("knowkeep_oss.model_adapter.extraction_cache_hit",return_value=True), \
                 patch("knowkeep_oss.model_adapter.extract_with_pi",return_value=[item]), \
                 patch("knowkeep_oss.model_adapter.reduction_cache_hit",return_value=True), \
                 patch("knowkeep_oss.model_adapter.reduce_with_pi",return_value=None), \
                 patch.object(model_adapter,"pi_available",return_value=True), \
                 patch.object(model_adapter,"_call_model_json",return_value=(uncertain,"pi")):
                self.assertEqual(runner.main(["--session-dir",str(sessions),"--vault",str(vault),"--output-dir",str(root/"preview"),"--dry-run","--write-vault","--no-install"]),0)
            self.assertFalse((vault/"03-项目"/"workflow-builder").exists())
            review=list((vault/"10-待审核").glob("*.md"))
            self.assertEqual(len(review),1)
            self.assertIn("status: 待审核",review[0].read_text(encoding="utf-8"))
            self.assertIn("kind: project",review[0].read_text(encoding="utf-8"))
            self.assertIn("疑似既有项目：AI工作流引擎",review[0].read_text(encoding="utf-8"))
            approved=review[0].read_text(encoding="utf-8").replace("status: 待审核","status: 审核通过").replace("project: workflow-builder","project: AI工作流引擎")
            review[0].write_text(approved,encoding="utf-8")
            self.assertEqual(runner.apply_approved_oss_candidates(vault,use_llm=False),1)
            self.assertFalse(review[0].exists())
            weekly=list(known.glob("项目周报-*.md"))
            self.assertEqual(len(weekly),1)
            self.assertIn("工作流构建修复",weekly[0].read_text(encoding="utf-8"))

    def test_project_context_candidate_uses_standard_template(self):
        item=MemoryItem(kind="project_context",title="飞书机器人",project="飞书机器人",
            description="简化群聊知识查询，作为团队知识入口。",body="飞书机器人接收查询并检索知识库。",
            final_solution="复用现有服务：减少重复维护。",delivery_status="已上线。",
            progress="持续提升回答覆盖率。",scope="chatgpt_web_sync_v2/knowkeep_oss 与 run_oss_capture.py",
            rejected_solutions="直接自建 Agent：重复实现模型调用链路。")
        rendered=render_candidate(item,"2026-11-30")
        self.assertIn("# 飞书机器人 - 项目上下文",rendered)
        headings=["## 项目定位与初衷","## 核心架构","## 核心设计决策（为什么这么做）",
                  "## 当前阶段与核心预期","## 代码目录与相关文档"]
        positions=[rendered.index(h) for h in headings]
        self.assertEqual(positions,sorted(positions))
        self.assertIn("- **代码入口**：chatgpt_web_sync_v2/knowkeep_oss 与 run_oss_capture.py",rendered)
        self.assertIn("- **已否决方案与原因（按需读取）**：03-项目/项目上下文/飞书机器人/否决项.md",rendered)
        self.assertIn("## 已否决方案（将同步至否决项.md）",rendered)
        self.assertIn("## AI 检索与来源（人审可略过）",rendered)
        self.assertIn("\n## 核心架构\n飞书机器人接收查询并检索知识库。",rendered)
        self.assertIn("\n## 核心设计决策（为什么这么做）\n复用现有服务：减少重复维护。",rendered)
        self.assertNotEqual(rendered.split("## 核心架构\n",1)[1].split("\n\n",1)[0],
                            rendered.split("## 核心设计决策（为什么这么做）\n",1)[1].split("\n\n",1)[0])
        self.assertIn("- **当前阶段**：已上线。",rendered)
        self.assertIn("- **核心预期**：持续提升回答覆盖率。",rendered)

    def test_format_veto_entries_splits_em_dash_into_solution_and_cause(self):
        import run_oss_capture as runner
        rendered=runner._format_veto_entries("旧版pi_session_capture 60KB盲切会话——碎片化流水账质量差，整体替换")
        self.assertIn("**旧版pi_session_capture 60KB盲切会话**",rendered)
        self.assertIn("**否决原因**：碎片化流水账质量差，整体替换",rendered)

    def test_llm_compare_routes_noop_and_update_and_skips_noop_output(self):
        import run_oss_capture as runner
        from knowkeep_oss.schemas import MemoryAction
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); vault=root/"vault"; vault.mkdir()
            (vault/"INDEX.md").write_text("# index",encoding="utf-8")
            session_dir=root/"sessions"; session_dir.mkdir()
            (session_dir/"input.jsonl").write_text("{}\n",encoding="utf-8")
            noop=MemoryItem(kind="knowledge",title="重复知识",answer="已有内容")
            update=MemoryItem(kind="knowledge",title="补充知识",answer="新内容")
            def compare(items,*args,**kwargs):
                out=[x.model_copy(deep=True) for x in items]
                out[0].action=MemoryAction.NOOP; out[0].comparison_decision="NOOP"
                out[1].action=MemoryAction.UPDATE; out[1].comparison_decision="UPDATE"
                out[1].target_note="02-主题知识/已有.md"; out[1].related_note_paths=[out[1].target_note]
                return out
            from knowkeep_oss import model_adapter
            with patch("knowkeep_oss.session_loader.load_jsonl",return_value=[Session(session_id="s",title="x",origin="Codex",messages=[Evidence(message_id="e")])]), \
                 patch("knowkeep_oss.model_adapter.extract_with_pi",return_value=[noop,update]), \
                 patch("knowkeep_oss.model_adapter.reduction_cache_hit",return_value=True), \
                 patch("knowkeep_oss.model_adapter.reduce_with_pi",return_value=None), \
                 patch("knowkeep_oss.model_adapter.compare_with_llm",side_effect=compare):
                runner.main(["--session-dir",str(session_dir),"--vault",str(vault),"--output-dir",str(root/"preview"),"--dry-run","--write-vault","--no-install"])
            previews=list((root/"preview").glob("*.md"))
            self.assertEqual(len(previews),1)
            self.assertNotIn("重复知识",previews[0].name)
            review=list((vault/"10-待审核").glob("*.md"))
            self.assertEqual(len(review),1)
            self.assertIn("target_note: 02-主题知识/已有.md",review[0].read_text(encoding="utf-8"))

    def test_llm_merge_overwrites_existing_and_none_falls_back_to_append(self):
        import run_oss_capture as runner
        with tempfile.TemporaryDirectory() as temp:
            vault=Path(temp); dest=vault/"02-主题知识/主题.md"; dest.parent.mkdir(parents=True)
            dest.write_text("# 主题\n\n既有内容\n",encoding="utf-8")
            review=vault/"10-待审核"; review.mkdir()
            candidate=review/"update.md"
            candidate.write_text("---\nstatus: 审核通过\nkind: knowledge\ntarget_note: 02-主题知识/主题.md\n---\n# 候选\n\n新增内容\n",encoding="utf-8")
            with patch("knowkeep_oss.model_adapter.merge_note_with_llm",return_value="# 主题\n\n智能合并\n"):
                self.assertEqual(runner.apply_approved_oss_candidates(vault),1)
            self.assertEqual(dest.read_text(encoding="utf-8"),"# 主题\n\n智能合并\n")
            candidate.write_text("---\nstatus: 审核通过\nkind: knowledge\ntarget_note: 02-主题知识/主题.md\n---\n# 候选\n\n追加内容\n",encoding="utf-8")
            with patch("knowkeep_oss.model_adapter.merge_note_with_llm",return_value=None):
                self.assertEqual(runner.apply_approved_oss_candidates(vault),1)
            self.assertIn("---\n\n## 候选\n\n追加内容",dest.read_text(encoding="utf-8"))

    def test_compare_with_llm_prompt_includes_index_and_rejects_missing_target(self):
        from knowkeep_oss import model_adapter
        item=MemoryItem(kind="knowledge",title="测试主题",answer="候选内容")
        with tempfile.TemporaryDirectory() as temp:
            vault=Path(temp); (vault/"INDEX.md").write_text("INDEX UNIQUE TEXT",encoding="utf-8")
            (vault/"02-主题知识").mkdir()
            prompts=[]
            def fake(prompt,*args,**kwargs):
                prompts.append(prompt)
                return ({"items":[{"idx":0,"action":"UPDATE","target_note":"02-主题知识/missing.md","reason":"相关主题"}]},"pi")
            with patch.object(model_adapter,"pi_available",return_value=True), patch.object(model_adapter,"_call_model_json",side_effect=fake):
                result=model_adapter.compare_with_llm([item],vault,no_cache=True)
            self.assertIn("INDEX UNIQUE TEXT",prompts[0])
            self.assertEqual(str(result[0].action),"ADD")
            self.assertIsNone(result[0].target_note)
            target="02-主题知识/真实.md"
            (vault/target).write_text("# 真实\n",encoding="utf-8")
            with patch.object(model_adapter,"pi_available",return_value=True), patch.object(model_adapter,"_call_model_json",return_value=({"items":[{"idx":0,"action":"UPDATE","target_note":target,"reason":"补充已有主题"}]},"pi")):
                accepted=model_adapter.compare_with_llm([item],vault,no_cache=True)
            self.assertEqual(accepted[0].target_note,target)
            self.assertEqual(accepted[0].related_note_paths,[target])

    def test_runner_scans_old_filename_when_session_file_was_recently_modified(self):
        import os, time
        import run_oss_capture as runner
        with tempfile.TemporaryDirectory() as temp:
            sessions=Path(temp)/"sessions"; sessions.mkdir()
            active=sessions/"rollout-2026-11-10.jsonl"
            active.write_text('{"type":"session_meta"}\n',encoding="utf-8")
            now=time.time()
            os.utime(active,(now,now))
            with patch("knowkeep_oss.session_loader.load_jsonl",return_value=[]) as load_jsonl:
                rc=runner.main(["--session-dir",str(sessions),"--vault",temp,"--output-dir",str(Path(temp)/"preview"),"--dry-run","--no-llm","--no-install"])
            self.assertEqual(rc,0)
            load_jsonl.assert_called_once_with([active])

    def test_antigravity_transcript_loader_extracts_only_dialogue(self):
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/".gemini"/"antigravity"/"brain"/"uuid-1"/".system_generated"/"logs"/"transcript.jsonl"
            p.parent.mkdir(parents=True)
            rows=[{"type":"USER_INPUT","step_index":1,"created_at":"2026-01-01T00:00:00Z","content":"question"},
                  {"type":"PLANNER_RESPONSE","step_index":2,"created_at":"2026-01-01T00:00:01Z","content":"answer","thinking":"hidden","tool_calls":[1]},
                  {"type":"ERROR_MESSAGE","content":"skip"},{"type":"SYSTEM_MESSAGE","content":"skip"},{"type":"GENERIC","content":"skip"}]
            p.write_text("\n".join(json.dumps(x) for x in rows),encoding="utf-8")
            session=load_jsonl([p])[0]
            self.assertEqual(session.origin,"Antigravity"); self.assertEqual(session.session_id,"uuid-1")
            self.assertEqual([(e.message_id,e.role,e.quote) for e in session.messages],[("ag-1","user","question"),("ag-2","assistant","answer")])

    def test_antigravity_baseline_first_full_scan_and_incremental_watermark(self):
        import os, time
        import run_oss_capture as runner
        with tempfile.TemporaryDirectory() as temp:
            home=Path(temp)/"home"; brain=home/".gemini"/"antigravity"/"brain"; brain.mkdir(parents=True)
            files=[]
            for name in ("old1","old2"):
                p=brain/name/".system_generated"/"logs"/"transcript.jsonl"; p.parent.mkdir(parents=True)
                p.write_text('{"type":"USER_INPUT","content":"hello"}\n',encoding="utf-8"); files.append(p)
                old=time.time()-30*86400; os.utime(p,(old,old))
            state=Path(temp)/"state.json"
            with patch("run_oss_capture.Path.home",return_value=home), patch.object(runner.config,"STATE_PATH",state), \
                 patch("knowkeep_oss.session_loader.load_jsonl",return_value=[]) as loader:
                runner.main(["--vault",temp,"--output-dir",str(Path(temp)/"preview"),"--no-llm","--no-install"])
                self.assertEqual(loader.call_args.args[0],files)
                recorded=json.loads(state.read_text(encoding="utf-8"))
                self.assertTrue(recorded.get("antigravity_baseline_at"))
                loader.reset_mock()
                runner.main(["--vault",temp,"--output-dir",str(Path(temp)/"preview"),"--no-llm","--no-install"])
                self.assertEqual(loader.call_args.args[0],[])
                loader.reset_mock()
                files[0].write_text('{"type":"USER_INPUT","content":"updated"}\n',encoding="utf-8")
                old=time.time()-30*86400; os.utime(files[0],(old,old))
                runner.main(["--vault",temp,"--output-dir",str(Path(temp)/"preview"),"--no-llm","--no-install"])
                self.assertEqual(loader.call_args.args[0],[files[0]])

    def test_clean_transcript_keeps_adjacent_dialogue_in_time_order(self):
        from knowkeep_oss.model_adapter import _write_clean_transcript, _build_session_prompt
        session=Session(session_id="transcript-test",title="title",origin="Codex",cwd="dir",messages=[
            Evidence(message_id="a2",timestamp="2026-01-02",quote="answer two",role="assistant"),
            Evidence(message_id="u1",timestamp="2026-01-01",quote="question",role="user"),
            Evidence(message_id="a1",timestamp="2026-01-01T00:01",quote="answer one",role="assistant")])
        with patch("knowkeep_oss.model_adapter.CACHE_DIR",Path(tempfile.gettempdir())/"knowkeep-test"/".cache"):
            path=_write_clean_transcript(session); content=path.read_text(encoding="utf-8")
            self.assertLess(content.index("USER: question"),content.index("ASSISTANT: answer one"))
            self.assertLess(content.index("ASSISTANT: answer one"),content.index("ASSISTANT: answer two"))
            prompt=_build_session_prompt(session,path)
            self.assertIn(f"TRANSCRIPT_FILE={path.resolve()}",prompt)
            self.assertIn("TRANSCRIPT_SHA256=",prompt)
        path.unlink(missing_ok=True); path.parent.rmdir()

    def test_incremental_slice_keeps_two_context_messages_and_marks_transcript_sections(self):
        import run_oss_capture as runner
        from knowkeep_oss.model_adapter import _write_clean_transcript, _build_session_prompt
        session=Session(session_id="incremental",title="title",origin="Codex",messages=[
            Evidence(message_id="m1",timestamp="2026-01-01T00:00:00Z",quote="old one",role="user"),
            Evidence(message_id="m2",timestamp="2026-01-01T00:01:00Z",quote="old two",role="assistant"),
            Evidence(message_id="m3",timestamp="2026-01-01T00:02:00Z",quote="old three",role="user"),
            Evidence(message_id="m4",timestamp="2026-01-01T00:02:00Z",quote="new same time",role="assistant"),
            Evidence(message_id="m5",timestamp="2026-01-01T00:03:00Z",quote="new later",role="user")])
        sliced,prefix_count=runner._slice_incremental_session(session,{"last_ts":"2026-01-01T00:02:00Z","last_message_id":"m3"})
        self.assertEqual(prefix_count,2)
        self.assertEqual([m.message_id for m in sliced.messages],["m2","m3","m4","m5"])
        with patch("knowkeep_oss.model_adapter.CACHE_DIR",Path(tempfile.gettempdir())/"knowkeep-test"/".cache"):
            path=_write_clean_transcript(sliced,prefix_count=prefix_count)
            content=path.read_text(encoding="utf-8")
            self.assertIn("## 历史前情（仅作上下文参考，严禁对本区重复提炼）",content)
            self.assertIn("## 新增待提炼对话（请仅针对本区内容提炼候选）",content)
            self.assertLess(content.index("old two"),content.index("new same time"))
            prompt=_build_session_prompt(sliced,path,prefix_count=prefix_count)
            self.assertIn("本次仅传入增量切片，请仅针对“新增待提炼对话”部分提炼候选，“历史前情”只用于理解反问/指代上下文。",prompt)
        path.unlink(missing_ok=True); path.parent.rmdir()

    def test_runner_persists_session_watermark_and_only_offline_extracts_appended_message(self):
        import os, time
        import run_oss_capture as runner
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); home=root/"home"; codex=home/".codex"/"sessions"; codex.mkdir(parents=True)
            source=codex/"rollout-current.jsonl"; source.write_text("first\n",encoding="utf-8")
            vault=root/"vault"; vault.mkdir(); state=root/"oss_capture_state.json"
            first=Session(session_id="s-watermark",title="incremental",origin="Codex",messages=[
                Evidence(message_id="m1",timestamp="2026-01-01T00:00:00Z",quote="history one",role="user"),
                Evidence(message_id="m2",timestamp="2026-01-01T00:01:00Z",quote="history two",role="assistant")])
            second=first.model_copy(update={"messages":first.messages+[Evidence(message_id="m3",timestamp="2026-01-01T00:02:00Z",quote="new message",role="user")]})
            seen=[]
            def offline_extract(session):
                seen.append([m.message_id for m in session.messages])
                return []
            with patch("run_oss_capture.Path.home",return_value=home), patch.object(runner.config,"STATE_PATH",state), \
                 patch("knowkeep_oss.session_loader.load_jsonl",side_effect=[[first],[second]]), \
                 patch("knowkeep_oss.extractor.extract_session",side_effect=offline_extract):
                args=["--vault",str(vault),"--output-dir",str(root/"preview"),"--no-llm","--no-install"]
                runner.main(args)
                recorded=json.loads(state.read_text(encoding="utf-8"))
                self.assertEqual(recorded["session_watermarks"]["s-watermark"],{"last_ts":"2026-01-01T00:01:00Z","last_message_id":"m2"})
                source.write_text("first\nappended\n",encoding="utf-8")
                now=time.time(); os.utime(source,(now,now))
                runner.main(args)
            self.assertEqual(seen,[["m1","m2"],["m3"]])
            recorded=json.loads(state.read_text(encoding="utf-8"))
            self.assertEqual(recorded["session_watermarks"]["s-watermark"]["last_message_id"],"m3")

    def test_knowledge_comparison_finds_matching_preference_note(self):
        with tempfile.TemporaryDirectory() as temp:
            vault=Path(temp)
            preference=vault/"01-个人偏好"/"ITC 黑盒验收.md"
            preference.parent.mkdir(parents=True)
            preference.write_text("# ITC 黑盒验收\n\n工程工作流 ITC 用例负责黑盒验收。\n",encoding="utf-8")
            item=MemoryItem(kind="knowledge",title="ITC 黑盒验收",slug_title="ITC 黑盒验收",
                body="工程工作流的 ITC 用例用于黑盒验收。")
            compared=compare_existing([item],VaultIndex(vault))[0]
            self.assertEqual(len(compared.related_note_paths),1)
            self.assertTrue(compared.related_note_paths[0].replace("\\","/").endswith("01-个人偏好/ITC 黑盒验收.md"))
            self.assertEqual(compared.comparison_decision,"UPDATE")
            self.assertEqual(compared.action.value,"UPDATE")
            self.assertIn("[[ITC 黑盒验收]]",compared.comparison_reason)
            self.assertNotEqual(compared.comparison_reason,"知识库尚无同主题笔记")

    def test_model_calls_fall_back_to_codex_for_extraction_and_reduction(self):
        from knowkeep_oss import model_adapter
        session=Session(session_id="fallback",title="Fallback",origin="Codex",messages=[Evidence(message_id="u1",quote="记住先核对日志再回答。",role="user")])
        payload={"items":[{"kind":"preference","title":"日志规则","topic":"日志规则","preference":"回答前先核对日志。","scope":"排查","generalization_proof":"用户明确提出","evidence_ids":["u1"]}]}
        first=MemoryItem(kind="project",title="相同主题一",body="相同主题",project="p",evidence=[Evidence(message_id="a")])
        second=MemoryItem(kind="project",title="相同主题二",body="相同主题",project="p",evidence=[Evidence(message_id="b")])
        with patch.object(model_adapter,"pi_available",return_value=True), patch.object(model_adapter,"codex_available",return_value=True), \
             patch.object(model_adapter,"_call_pi",side_effect=__import__("subprocess").TimeoutExpired("pi",10)), \
             patch.object(model_adapter,"_call_codex",return_value=json.dumps(payload)):
            extracted=model_adapter.extract_with_pi(session,no_cache=True)
            self.assertEqual(len(extracted),1)
            self.assertEqual(extracted[0].kind,"preference")
        with patch.object(model_adapter,"pi_available",return_value=True), patch.object(model_adapter,"codex_available",return_value=True), \
             patch.object(model_adapter,"_call_pi",side_effect=RuntimeError("pi failed")), \
             patch.object(model_adapter,"_call_codex",return_value='{"items":[]}'):
            reduced=model_adapter.reduce_with_pi([first,second],no_cache=True)
            self.assertEqual(len(reduced),2)
            self.assertTrue(all(isinstance(item,MemoryItem) for item in reduced))

    def test_call_codex_uses_ephemeral_read_only_and_no_mcp_without_pi(self):
        from knowkeep_oss import model_adapter
        captured={}
        def fake_run(cmd,**kwargs):
            captured["cmd"]=cmd; captured.update(kwargs)
            Path(cmd[cmd.index("-o")+1]).write_text('{"items":[]}',encoding="utf-8")
            return type("Result",(),{"returncode":0,"stderr":""})()
        with patch.object(model_adapter.shutil,"which",side_effect=lambda name: "codex.exe" if name=="codex" else None), \
             patch.object(model_adapter.subprocess,"run",side_effect=fake_run):
            self.assertEqual(model_adapter._call_codex("prompt"),'{"items":[]}')
        cmd=captured["cmd"]
        self.assertIn("--ephemeral",cmd)
        self.assertEqual(cmd[cmd.index("-s")+1],"read-only")
        self.assertEqual(cmd[cmd.index("-c")+1],"mcp_servers={}")
        self.assertIn("--add-dir",cmd)
        self.assertTrue(cmd[cmd.index("--add-dir")+1].endswith(".transcripts"))
        self.assertEqual(cmd[-1],"-")
        self.assertIn("prompt",captured["input"])

    def test_runner_counts_offline_fallback_when_both_model_engines_fail(self):
        import run_oss_capture as runner
        session=Session(session_id="offline",title="offline",origin="Codex",messages=[Evidence(message_id="u1",quote="记住先核对日志再回答。",role="user")])
        with tempfile.TemporaryDirectory() as temp, \
             patch("knowkeep_oss.session_loader.load_sqlite",return_value=[session]), \
             patch("knowkeep_oss.model_adapter.extract_with_pi",side_effect=RuntimeError("pi and codex failed")):
            rc=runner.main(["--session-dir",str(Path(temp)/"sessions"),"--vault",temp,"--output-dir",str(Path(temp)/"preview"),"--dry-run","--no-install"])
            self.assertEqual(rc,0)
            self.assertEqual(runner._LAST_OFFLINE_FALLBACKS,1)
        with patch.object(runner,"main",side_effect=lambda *_args: (setattr(runner,"_LAST_OFFLINE_FALLBACKS",2) or 1)):
            log=runner.run_daily_oss_capture()
        self.assertIn("离线兜底=2",log)
        self.assertNotIn("exit=0",log)

    def test_project_items_write_directly_to_weekly_doc_and_review_only_other_kinds(self):
        import run_oss_capture as runner
        with tempfile.TemporaryDirectory() as temp:
            vault=Path(temp); out=Path(temp)/"preview"
            project=MemoryItem(kind="project",title="完成部署",slug_title="部署重试修复",project="feishu_knowledge_bot",delivery_status="已完成",progress="修复完成并通过验证。")
            knowledge=MemoryItem(kind="knowledge",title="重试机制",answer="指数退避。")
            preference=MemoryItem(kind="preference",title="验证规则",preference="运行测试。",generalization_proof="长期规则")
            with patch.object(__import__("knowkeep_oss.config",fromlist=["STATE_PATH"]),"STATE_PATH",Path(temp)/"state.json"), \
                 patch("knowkeep_oss.session_loader.load_sqlite",return_value=[]), \
                 patch("knowkeep_oss.extractor.consolidate",return_value=[project,knowledge,preference]), \
                 patch("knowkeep_oss.extractor.compare_existing"), \
                 patch("knowkeep_oss.model_adapter.reduce_with_pi",return_value=None):
                self.assertEqual(runner.main(["--vault",str(vault),"--output-dir",str(out),"--write-vault","--no-llm","--no-install"]),0)
            weekly=list((vault/"03-项目").glob("*/项目周报-*.md"))
            self.assertEqual(len(weekly),1)
            self.assertIn("部署重试修复",weekly[0].read_text(encoding="utf-8"))
            review=list((vault/"10-待审核").glob("*.md"))
            self.assertEqual(len(review),2)
            self.assertEqual({parse_markdown(p.read_text(encoding="utf-8"))[0]["kind"] for p in review},{"knowledge","preference"})

    def test_weekly_project_topic_is_idempotently_replaced(self):
        with tempfile.TemporaryDirectory() as temp:
            item=MemoryItem(kind="project",title="需求推进",slug_title="需求推进",project="DLP终端",delivery_status="已提交本地分支",progress="第一版完成。")
            path=write_weekly_project_items(Path(temp),[item],"2026-11-25")
            text1=path.read_text(encoding="utf-8")
            self.assertIn("### 需求推进 <!-- topic:",text1)
            self.assertNotIn("持续优化",text1)
            self.assertEqual(text1.count("## AI 检索与来源（人审可略过）"),1)
            item.progress="第二版已完成并通过验证。"
            write_weekly_project_items(Path(temp),[item],"2026-11-25")
            text2=path.read_text(encoding="utf-8")
            self.assertEqual(len(__import__("re").findall(r"<!-- topic:",text2)),1)
            self.assertIn("需求推进（持续优化）",text2)
            self.assertEqual(text2.count("## 未完成/遗留（什么没做）"),1)

    def test_weekly_project_path_sanitizes_windows_filename_characters(self):
        with tempfile.TemporaryDirectory() as temp:
            item=MemoryItem(kind="project",title="T",slug_title="T",project="A/B:*?项目",delivery_status="待处理")
            path=write_weekly_project_items(Path(temp),[item],"2026-11-25")
            self.assertEqual(path.parent.name,"A_B___项目")
            self.assertEqual(path.name,"项目周报-2026-W48（11.23-11.29）.md")

    def test_weekly_numbered_first_line_is_indented_and_ai_context_is_at_end(self):
        with tempfile.TemporaryDirectory() as temp:
            item=MemoryItem(kind="project",title="T",slug_title="编号格式",project="AI工作流引擎",
                final_solution="1. 第一项\n2. 第二项",ai_context="source anchors")
            path=write_weekly_project_items(Path(temp),[item],"2026-11-25")
            text=path.read_text(encoding="utf-8")
            self.assertIn("### 编号格式 <!-- topic:",text)
            self.assertIn("- **解决方案**：\n  1. 第一项\n  2. 第二项",text)
            self.assertNotIn("**解决方案**：1.",text)
            self.assertLess(text.index("## AI 检索与来源（人审可略过）"),text.index("- **编号格式**：source anchors"))

    def test_weekly_project_doc_keeps_full_item_context_and_clean_overview_lines(self):
        with tempfile.TemporaryDirectory() as temp:
            item=MemoryItem(kind="project",title="DLP需求工作流",slug_title="需求工作流端到端验证",project="DLP终端",
                description="完整问题描述第一行。\n补充问题背景。",final_solution="解决方案细节。",progress="当前进展仍有待处理项。",
                delivery_status="部分完成",ai_context="run-id 与验证门禁上下文")
            path=write_weekly_project_items(Path(temp),[item],"2026-11-25")
            text=path.read_text(encoding="utf-8")
            for value in ("## 本周完成与待办总览","## 已完成（做了什么）","完整问题描述第一行。","补充问题背景。","解决方案细节。","当前进展仍有待处理项。","run-id 与验证门禁上下文"):
                self.assertIn(value,text)
            self.assertEqual(text.count("## 未完成/遗留（什么没做）"),1)
            self.assertEqual(text.count("## AI 检索与来源（人审可略过）"),1)
            self.assertNotIn("**AI 检索上下文**",text)
            self.assertRegex(text,r"(?m)^- \*\*完成\*\*：需求工作流端到端验证$")
            self.assertNotRegex(text,r"(?m)^- \*\*完成\*\*:.*\\n")
            history=(Path(temp)/"03-项目/项目历史总览.md").read_text(encoding="utf-8")
            self.assertIn("DLP终端 / 需求工作流端到端验证",history)
            self.assertNotIn("完整问题描述",history)
            self.assertNotIn("run-id 与验证门禁上下文",history)

    def test_weekly_pruning_archives_oldest_week_summaries(self):
        from knowkeep_oss.vault_store import prune_weekly_project_docs
        with tempfile.TemporaryDirectory() as temp:
            folder=Path(temp)/"03-项目"; folder.mkdir(parents=True)
            project_folder=folder/"DLP终端"; project_folder.mkdir()
            other_folder=folder/"AI工作流引擎"; other_folder.mkdir()
            for week in range(1,13):
                path=project_folder/f"项目周报-2026-W{week:02d}（01.01-01.07）.md"
                path.write_text(f"# DLP终端 周报 2026-W{week:02d}（01.01-01.07）\n\n## 本周完成与待办总览\n\n## 已完成（做了什么）\n- 第{week}周事项 <!-- topic:{week:012x}:1 -->\n\n## 未完成/遗留（什么没做）\n- 第{week}周待办 <!-- topic:{week+100:012x}:1 -->\n",encoding="utf-8")
                if week <= 11:
                    (other_folder/path.name).write_text(f"# AI工作流引擎 周报 2026-W{week:02d}（01.01-01.07）\n\n## 本周完成与待办总览\n\n## 已完成（做了什么）\n- 引擎事项{week} <!-- topic:{week+200:012x}:1 -->\n",encoding="utf-8")
            removed=prune_weekly_project_docs(Path(temp))
            history=(folder/"项目历史总览.md").read_text(encoding="utf-8")
            self.assertEqual(len(removed),3)
            self.assertEqual(len(list(project_folder.glob("项目周报-*.md"))),10)
            self.assertEqual(len(list(other_folder.glob("项目周报-*.md"))),10)
            for week in (1,2):
                self.assertIn(f"2026-W{week:02d}",history)
                self.assertIn(f"DLP终端 / 第{week}周事项",history)
                self.assertIn(f"DLP终端 / 第{week}周待办",history)

    def test_week_rollover_archives_old_reports_from_every_project_and_refreshes_index(self):
        from knowkeep_oss.vault_store import rollover_weekly_project_docs
        with tempfile.TemporaryDirectory() as temp:
            vault=Path(temp); projects=vault/"03-项目"
            for name in ("无本周更新项目","本周有更新项目"):
                folder=projects/name; folder.mkdir(parents=True)
                (folder/"项目周报-2026-W48（11.23-11.29）.md").write_text(
                    f"# {name} 周报 2026-W48（11.23-11.29）\n\n## 已完成（做了什么）\n- W48关键事项 <!-- topic:abcdef123456:1 -->\n",encoding="utf-8")
            current=projects/"本周有更新项目"/"项目周报-2026-W49（11.30-12.06）.md"
            current.write_text("# 本周有更新项目 周报 2026-W49（11.30-12.06）\n",encoding="utf-8")
            removed=rollover_weekly_project_docs(vault,"2026-W49")
            self.assertEqual(len(removed),2)
            self.assertEqual(list((projects/"无本周更新项目").glob("项目周报-*.md")),[])
            self.assertEqual([p.name for p in (projects/"本周有更新项目").glob("项目周报-*.md")],[current.name])
            history=(projects/"项目历史总览.md").read_text(encoding="utf-8")
            self.assertIn("## 已归档简明记录",history)
            self.assertIn("## 当前及历史需求与 Bug 简明记录",history)
            self.assertIn("2026-W48 / 无本周更新项目 / W48关键事项",history)
            self.assertIn("2026-W48 / 本周有更新项目 / W48关键事项",history)
            index_text=(vault/"INDEX.md").read_text(encoding="utf-8")
            self.assertIn("03-项目/本周有更新项目/",index_text)
            self.assertNotIn("无本周更新项目",index_text)

    def test_consolidate_merges_all_project_context_candidates_by_project(self):
        items=[MemoryItem(kind="project_context",title=f"上下文候选{i}",project="个人知识沉淀",body=f"架构点{i}",final_solution=f"决策点{i}",evidence=[Evidence(message_id=f"m{i}")]) for i in range(5)]
        merged=consolidate(items)
        self.assertEqual(len(merged),1)
        self.assertEqual(len(merged[0].evidence),5)
        self.assertTrue(all(f"架构点{i}" in merged[0].body for i in range(5)))
        self.assertTrue(all(f"决策点{i}" in merged[0].final_solution for i in range(5)))

    def test_offline_compare_existing_marks_fully_covered_context_noop(self):
        with tempfile.TemporaryDirectory() as temp:
            vault=Path(temp); target="03-项目/项目上下文/个人知识沉淀/项目上下文.md"
            note=vault/target; note.parent.mkdir(parents=True)
            note.write_text("项目定位自动沉淀会话知识。核心架构由采集、提炼、审核、合并入库组成。决策按项目生成周报。",encoding="utf-8")
            item=MemoryItem(kind="project_context",title="个人知识沉淀",project="个人知识沉淀",description="项目定位自动沉淀会话知识。",body="核心架构由采集、提炼、审核、合并入库组成。",final_solution="决策按项目生成周报。")
            compare_existing([item],VaultIndex(vault))
            self.assertEqual(getattr(item.action,"value",item.action),"NOOP")

    def test_compare_with_llm_sends_project_context_excerpt_and_preserves_noop(self):
        from knowkeep_oss import model_adapter
        with tempfile.TemporaryDirectory() as temp:
            vault=Path(temp); (vault/"INDEX.md").write_text("project context route",encoding="utf-8")
            target="03-项目/项目上下文/个人知识沉淀/项目上下文.md"
            note=vault/target; note.parent.mkdir(parents=True); note.write_text("既有正式架构定位 UNIQUE_CONTEXT_TEXT",encoding="utf-8")
            item=MemoryItem(kind="project_context",title="上下文",project="个人知识沉淀",description="已覆盖")
            prompt=[]
            def answer(value,*args,**kwargs):
                prompt.append(value)
                return ({"items":[{"idx":0,"action":"NOOP","target_note":"","reason":"正式笔记已覆盖，无增量"}]},"pi")
            with patch.object(model_adapter,"pi_available",return_value=True),patch.object(model_adapter,"_call_model_json",side_effect=answer):
                result=model_adapter.compare_with_llm([item],vault,no_cache=True)
            self.assertIn("UNIQUE_CONTEXT_TEXT",prompt[0])
            self.assertEqual(getattr(result[0].action,"value",result[0].action),"NOOP")

    def test_personal_knowledge_workspace_development_is_project_not_context(self):
        from knowkeep_oss.model_adapter import _parse_extraction
        session=Session(session_id="s",title="功能改造",origin="Codex",cwd="C:/work/chatgpt_web_sync_v2",messages=[Evidence(message_id="e",quote="完成了脚本改造和 Bug 修复",role="user")])
        parsed=_parse_extraction({"items":[{"kind":"project_context","title":"个人知识沉淀","project":"个人知识沉淀","description":"功能开发" ,"evidence_ids":["e"]}]},session)
        self.assertEqual(len(parsed),1)
        self.assertEqual((parsed[0].kind,parsed[0].project),("project","个人知识沉淀"))

    def test_review_candidate_duplicate_target_is_skipped(self):
        import run_oss_capture as runner
        with tempfile.TemporaryDirectory() as temp:
            review=Path(temp); (review/"old.md").write_text("---\nkind: project_context\ntarget_note: 03-项目/项目上下文/X/项目上下文.md\n---\n# X\n",encoding="utf-8")
            item=MemoryItem(kind="project_context",title="完全不同标题",project="X",target_note="03-项目/项目上下文/X/项目上下文.md")
            self.assertTrue(runner._review_candidate_exists(review,item,"# anything"))
    def test_update_vault_index_routes_relative_notes_and_excludes_index_from_search(self):
        with tempfile.TemporaryDirectory() as temp:
            vault=Path(temp)
            note=vault/"01-个人偏好"/"验证规则.md"; note.parent.mkdir(parents=True)
            note.write_text("# 验证规则\n\n## 代码修改后验证\n运行相关测试并报告结果。\n",encoding="utf-8")
            (vault/"02-主题知识").mkdir()
            (vault/"02-主题知识/编码.md").write_text("# Windows 编码\n\n## subprocess 输出编码\n",encoding="utf-8")
            (vault/"03-项目").mkdir()
            (vault/"03-项目/DLP.md").write_text("# DLP 终端\n\n## USB 只读策略排障\n",encoding="utf-8")
            weekly_dir=vault/"03-项目/AI工作流引擎"; weekly_dir.mkdir()
            (weekly_dir/"项目周报-2026-W48（11.23-11.29）.md").write_text("# AI工作流引擎 周报 2026-W48（11.23-11.29）\n\n## 本周完成与待办总览\n\n### AI工作流引擎\n- **完成**：UT门禁修复\n",encoding="utf-8")
            index_path=update_vault_index(vault)
            content=index_path.read_text(encoding="utf-8")
            self.assertIn("## 必读规范（所有会话均需先读）",content)
            self.assertNotIn("## 核心协作规则（常驻遵守）",content)
            for expected in ("01-个人偏好/验证规则.md", "03-项目/AI工作流引擎/", "ai-workflow"):
                self.assertIn(expected,content)
            self.assertNotIn("02-主题知识",content)
            self.assertNotIn("项目周报-2026-W48",content)
            self.assertNotIn("包含的具体要求",content)
            self.assertNotIn("NOT_",content)
            self.assertNotIn(str(vault),content)
            self.assertNotIn("C:/Users/",content)
            self.assertNotIn("C:\\Users\\",content)
            index=VaultIndex(vault)
            self.assertFalse(any(path.name=="INDEX.md" for path,_ in index.notes))
            self.assertNotIn(index_path,index.search("协作规则"))

    def test_update_vault_index_requires_communication_and_couples_coding_with_testing(self):
        with tempfile.TemporaryDirectory() as temp:
            vault = Path(temp)
            pref_dir = vault / "01-个人偏好"
            pref_dir.mkdir(parents=True)
            for name in ("沟通与分析.md", "编码与交付.md", "测试与验证.md", "协作与文档偏好.md", "学习方法.md"):
                (pref_dir / name).write_text(f"# {name[:-3]}\n\n## 示例\n- 偏好：示例。\n", encoding="utf-8")

            content = update_vault_index(vault).read_text(encoding="utf-8")
            must_read = content.split("## 必读规范（所有会话均需先读）", 1)[1].split("## 按需查阅索引", 1)[0]
            table = content.split("### 01-个人偏好（按触发条件选读）", 1)[1].split("### 03-项目", 1)[0]
            self.assertIn("01-个人偏好/沟通与分析.md", must_read)
            self.assertNotIn("沟通与分析.md", table)
            coupled_row = next(line for line in table.splitlines() if "编码与交付.md" in line)
            self.assertIn("01-个人偏好/测试与验证.md", coupled_row)
            self.assertIn("协作与文档偏好.md", table)
            self.assertIn("学习方法.md", table)

    def test_approved_archive_refreshes_vault_index_even_when_review_folder_missing(self):
        import run_oss_capture as runner
        with tempfile.TemporaryDirectory() as temp:
            vault=Path(temp)
            review=vault/"10-待审核"; review.mkdir()
            candidate=review/"knowledge-001-subprocess 编码机制.md"
            candidate.write_text("---\nstatus: 审核通过\nkind: knowledge\n---\n# subprocess 编码机制\n\n说明子进程编码配置。\n",encoding="utf-8")
            self.assertEqual(runner.apply_approved_oss_candidates(vault),1)
            self.assertTrue((vault/"02-主题知识/subprocess 编码机制.md").is_file())
            self.assertTrue((vault/"INDEX.md").is_file())
            self.assertEqual(runner.apply_approved_oss_candidates(vault),0)

    def session(self, sid, origin, texts, title="DLP 终端工作流", cwd=""):
        return Session(session_id=sid,title=title,origin=origin,cwd=cwd,messages=[Evidence(message_id=f"{sid}-{i}",timestamp=f"2026-11-24T0{i}:00:00Z",quote=t) for i,t in enumerate(texts)])

    def test_base64_and_usb_chunks_reduce_to_one_final_project_each(self):
        a=self.session("pi-a","Pi",["Base64UrlCodec 开始实现", "Base64UrlCodec 编译中", "Base64UrlCodec 最终停在 ITC v3"],"Base64UrlCodec")
        b=self.session("cx-a","Codex",["Base64UrlCodec 中间测试失败", "Base64UrlCodec 修复完成并通过测试"],"Base64UrlCodec")
        u1=self.session("pi-u1","Pi",["USB 只读四通道开始改造","USB 只读四通道测试失败"],"USB只读")
        u2=self.session("cx-u2","Codex",["USB 只读四通道最终修复完成"],"USB只读")
        merged=consolidate(x for s in (a,b,u1,u2) for x in extract_session(s))
        base=[x for x in merged if x.project=="DLP终端" and "Base64" in x.title]
        usb=[x for x in merged if x.project=="DLP终端" and "USB" in x.title]
        self.assertEqual(len(base),1); self.assertEqual(len(usb),1)
        self.assertGreaterEqual(len(base[0].evidence),4)
        self.assertEqual(set(base[0].origins),{"Pi","Codex"})

    def test_single_followup_and_project_state_are_filtered_from_preference_and_knowledge(self):
        s=self.session("x","Codex",["你把问题发给我", "这个是改的脚本吧，用脚本验证过了吗", "run.bat 改为纯 ASCII 后的修复落地状态如何？父仓库已提交"],"run.bat 状态")
        out=extract_session(s)
        self.assertFalse(any(x.kind=="preference" for x in out))
        self.assertFalse(any(x.kind=="knowledge" for x in out))
        with self.assertRaises(ValueError): MemoryItem(kind="preference",title="x",body="y")

    def test_llm_preference_without_fixed_long_term_phrase_is_preserved(self):
        from knowkeep_oss.model_adapter import _parse_extraction
        evidence=Evidence(message_id="u-pref",quote="排查时先读日志再回答，避免让我反复尝试。",role="user")
        session=Session(session_id="pref-session",title="项目排查",origin="Codex",cwd="",messages=[evidence])
        for proof in (None, ""):
            with self.subTest(proof=proof):
                out=_parse_extraction({"items":[{"kind":"preference","title":"排查纪律","topic":"排查纪律",
                    "preference":"回答前先检查日志并给出已验证结论。","scope":"跨任务排查",
                    "generalization_proof":proof,"evidence_ids":["u-pref"]}]},session)
                self.assertEqual(len(out),1)
                self.assertEqual(out[0].kind,"preference")
                self.assertEqual(out[0].generalization_proof,"由用户明确提出的通用协作/执行约束支持")

    def test_project_normalization_and_origin_metadata(self):
        item=MemoryItem(kind="project",title="T",body="B",project="[DLP 终端工程工作流（ai-workflow）]",origins=["Codex"])
        self.assertEqual(item.project,"ai-workflow")
        feishu=MemoryItem(kind="project",title="feishu_knowledge_bot 增加重试",body="服务端 429 后重试",project="DLP终端")
        self.assertEqual(feishu.project,"feishu_knowledge_bot")
        md=render_candidate(item,"2026-11-24")
        meta,_,_=parse_markdown(md)
        self.assertEqual(meta["origin"],"Codex")
        self.assertEqual(md.count("对比结论："),0)

    def test_comparison_and_archive_scaffolding_are_clean(self):
        raw="""---\nstatus: 审核通过\nkind: knowledge\n---\n# 机制\n\n真实正文。\n\n已有内容对比：已读取笔记全文，判断重复。\n\n文件字节偏移 3823216–8746265\n<!-- knowledge-merge:batch -->\n"""
        clean=clean_body(raw)
        self.assertIn("真实正文",clean)
        self.assertNotIn("已有内容对比",clean)
        self.assertNotIn("3823216",clean)
        self.assertNotIn("knowledge-merge",clean)

    def test_sqlite_loader_keeps_origin_and_user_spine(self):
        with tempfile.TemporaryDirectory() as d:
            db=Path(d)/"x.sqlite"
            import sqlite3
            c=sqlite3.connect(db)
            c.executescript("create table conversations(conversation_id text,title text); create table messages(conversation_id text,message_id text,role text,text text,ordinal int,captured_at_utc text);")
            c.execute("insert into conversations values('s','title')")
            c.executemany("insert into messages values('s',?,?,?,?,?)",[("u","user","question",0,"2026-11-24"),("a","assistant","answer",1,"2026-11-24")]); c.commit();c.close()
            sessions=load_sqlite(db)
            self.assertEqual(sessions[0].origin,"Codex")
            self.assertEqual(len(sessions[0].messages),2)

    def test_jsonl_loader_keeps_codex_tool_evidence_and_workspace_filter(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/".codex"; root.mkdir()
            p=root/"rollout-2026-11-24.jsonl"
            rows=[{"type":"session_meta","payload":{"session_id":"s","cwd":"D:/dlp"}},
                  {"type":"response_item","timestamp":"2026-11-24T01:00Z","payload":{"type":"message","role":"user","content":[{"type":"input_text","text":"Base64UrlCodec"}]}},
                  {"type":"response_item","timestamp":"2026-11-24T02:00Z","payload":{"type":"custom_tool_call_output","output":[{"type":"input_text","text":"feature-2026-11-23T17-08-12-303 SUCCEEDED"}]}}]
            p.write_text("\n".join(json.dumps(r) for r in rows),encoding="utf8")
            session=load_jsonl([p])[0]
            self.assertEqual(session.origin,"Codex")
            self.assertEqual([m.role for m in session.messages],["user","tool"])
            self.assertIn("SUCCEEDED",session.messages[1].quote)
            own=self.session("own","Codex",["Base64UrlCodec 完成"],cwd="C:/work/chatgpt_web_sync_v2")
            self.assertEqual(extract_session(own),[])

    def test_llm_preference_with_business_terms_is_not_rewritten_in_dlp_workspace(self):
        from knowkeep_oss.model_adapter import _parse_extraction
        evidence=Evidence(message_id="pref-dlp",quote="记住，排查 rjepagent 故障时先核对日志再回答。",role="user")
        session=Session(session_id="pref-dlp",title="DLP 排查偏好",origin="Codex",cwd="C:/work/dlp-endpoint-v130-wt",messages=[evidence])
        result=_parse_extraction({"items":[{"kind":"preference","title":"排查日志规则","topic":"排查规则",
            "preference":"排查 rjepagent 时先核对日志再回答。","scope":"跨任务排查",
            "generalization_proof":"用户明确提出的规则","evidence_ids":["pref-dlp"]}]},session)
        self.assertEqual(len(result),1)
        self.assertEqual(result[0].kind,"preference")

    def test_maintenance_session_still_extracts_preferences_only(self):
        from knowkeep_oss.model_adapter import _parse_extraction
        session=self.session("maint-pref","Codex",[
            "记住，代码修改前先阅读相关测试。",
            "Base64UrlCodec 项目已完成，原因是测试通过。"
        ],title="knowkeep_oss 维护",cwd="C:/work/chatgpt_web_sync_v2")
        offline=extract_session(session)
        self.assertEqual([item.kind for item in offline],["preference"])
        payload={"items":[
            {"kind":"preference","title":"修改前检查","topic":"修改前检查","preference":"修改前先阅读测试。",
             "scope":"代码修改","generalization_proof":"用户明确提出","evidence_ids":["maint-pref-0"]},
            {"kind":"project","title":"Base64 项目进展","body":"已完成","project":"DLP终端","evidence_ids":["maint-pref-1"]},
            {"kind":"knowledge","title":"测试原理","body":"原因是测试通过","question":"测试原理","answer":"测试通过","evidence_ids":["maint-pref-1"]}
        ]}
        llm=_parse_extraction(payload,session)
        self.assertEqual([item.kind for item in llm],["preference"])

    def test_maintenance_session_allows_project_context_but_filters_project_and_knowledge(self):
        from knowkeep_oss.model_adapter import _parse_extraction
        session=self.session("maint-context","Codex",["个人知识沉淀项目采用分层采集架构，否决了按批次拆文档。"],
            title="knowkeep_oss 维护",cwd="C:/work/chatgpt_web_sync_v2")
        out=_parse_extraction({"items":[
            {"kind":"project_context","title":"个人知识沉淀","project":"个人知识沉淀",
             "progress":"定位：按主题增量沉淀。\n架构：采集、审核、入库分层。","rejected_solutions":"按批次拆文档：不利于主题增量合并。",
             "evidence_ids":["maint-context-0"]},
            {"kind":"project","title":"普通进展","evidence_ids":["maint-context-0"]},
            {"kind":"knowledge","title":"普通知识","evidence_ids":["maint-context-0"]}
        ]},session)
        self.assertEqual([item.kind for item in out],["project_context"])

    def test_project_context_comparison_uses_dedicated_path_for_add_and_update(self):
        from knowkeep_oss import model_adapter
        item=MemoryItem(kind="project_context",title="AI工作流引擎",project="AI工作流引擎")
        with tempfile.TemporaryDirectory() as temp:
            vault=Path(temp)
            offline=compare_existing([item.model_copy(deep=True)],VaultIndex(vault))[0]
            target="03-项目/项目上下文/AI工作流引擎/项目上下文.md"
            self.assertEqual(offline.target_note,target)
            self.assertEqual(offline.action.value,"ADD")
            existing=vault/target; existing.parent.mkdir(parents=True); existing.write_text("# 项目上下文\n",encoding="utf-8")
            with patch.object(model_adapter,"pi_available",return_value=False),patch.object(model_adapter,"codex_available",return_value=False):
                llm_path=model_adapter.compare_with_llm([item],vault)
            self.assertEqual(llm_path[0].target_note,target)
            self.assertEqual(llm_path[0].action.value,"UPDATE")
            self.assertEqual(llm_path[0].related_note_paths,[target])
            self.assertEqual(llm_path[0].comparison_reason,"关联既有项目上下文 [[项目上下文]]")

    def test_project_context_routes_to_review_and_apply_updates_context_veto_and_index(self):
        import run_oss_capture as runner
        item=MemoryItem(kind="project_context",title="个人知识沉淀",project="个人知识沉淀",
            progress="定位：按主题增量沉淀。\n架构：采集、审核、入库分层。\n预期：持续累积项目决策。",
            rejected_solutions="按批次拆文档：不利于主题增量合并。",evidence=[Evidence(message_id="context-1")])
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); vault=root/"vault"; vault.mkdir()
            session_dir=root/"sessions"; session_dir.mkdir()
            (session_dir/"input.jsonl").write_text("{}\n",encoding="utf-8")
            with patch("knowkeep_oss.session_loader.load_jsonl",return_value=[Session(session_id="ctx",title="项目架构",origin="Codex",messages=[Evidence(message_id="context-1")])]), \
                 patch("knowkeep_oss.model_adapter.extract_with_pi",return_value=[item]), \
                 patch("knowkeep_oss.model_adapter.reduction_cache_hit",return_value=True), \
                 patch("knowkeep_oss.model_adapter.reduce_with_pi",return_value=None):
                runner.main(["--session-dir",str(session_dir),"--vault",str(vault),"--output-dir",str(root/"preview"),"--dry-run","--write-vault","--no-install"])
            review=list((vault/"10-待审核").glob("*.md"))
            self.assertEqual(len(review),1)
            self.assertIn("target_note: 03-项目/项目上下文/个人知识沉淀/项目上下文.md",review[0].read_text(encoding="utf-8"))
            review[0].write_text(review[0].read_text(encoding="utf-8").replace("status: 待审核","status: 审核通过"),encoding="utf-8")
            self.assertEqual(runner.apply_approved_oss_candidates(vault,use_llm=False),1)
            context=vault/"03-项目/项目上下文/个人知识沉淀/项目上下文.md"
            veto=vault/"03-项目/项目上下文/个人知识沉淀/否决项.md"
            context_text=context.read_text(encoding="utf-8")
            veto_text=veto.read_text(encoding="utf-8")
            self.assertIn("# 个人知识沉淀 - 项目上下文",context_text)
            self.assertIn("## 核心架构",context_text)
            self.assertIn("## 核心设计决策（为什么这么做）",context_text)
            self.assertNotRegex(context_text,r"(?m)^## 已否决方案")
            self.assertIn("# 个人知识沉淀 - 否决项",veto_text)
            self.assertIn("- **否决原因**：不利于主题增量合并。",veto_text)
            self.assertIn("03-项目/项目上下文/个人知识沉淀/项目上下文.md",(vault/"INDEX.md").read_text(encoding="utf-8"))
            second=vault/"10-待审核/context-second.md"
            second.write_text("---\nstatus: 审核通过\nkind: project_context\nproject: 个人知识沉淀\n---\n# 项目上下文：个人知识沉淀\n\n## 项目定位与初衷\n新增定位。\n\n## 已否决方案（将同步至否决项.md）\n改用批次归档：无法维护持续上下文。\n",encoding="utf-8")
            def merge(existing,candidate,target,**kwargs):
                return existing.rstrip()+"\n\n合并新增："+candidate.splitlines()[0]+"\n"
            with patch("knowkeep_oss.model_adapter.merge_note_with_llm",side_effect=merge) as merge_mock:
                self.assertEqual(runner.apply_approved_oss_candidates(vault,use_llm=True),1)
            self.assertEqual(merge_mock.call_count,2)
            self.assertIn("合并新增",context.read_text(encoding="utf-8"))
            self.assertNotRegex(context.read_text(encoding="utf-8"),r"(?m)^## 已否决方案")
            self.assertIn("合并新增",veto.read_text(encoding="utf-8"))

    def test_cross_session_429_retry_is_one_project_with_both_origins(self):
        a=MemoryItem(kind="project",title="call_pi 全错误重试",body="429 和网络错误重试 5 次",project="飞书知识机器人",origins=["Pi"],session_ids=["p"],evidence=[Evidence(message_id="p1")])
        b=MemoryItem(kind="project",title="机器人 LLM 429 失败重试",body="429 限流时重试后恢复",project="feishu-kb-bot",origins=["Codex"],session_ids=["c"],evidence=[Evidence(message_id="c1")])
        out=consolidate([a,b])
        self.assertEqual(len(out),1)
        self.assertEqual(set(out[0].origins),{"Pi","Codex"})

    def test_usb_readonly_cross_session_variants_merge(self):
        a=MemoryItem(kind="project",title="USB策略按通道拆分重构完成",body="只读独立通道",project="DLP终端",origins=["Pi"],evidence=[Evidence(message_id="u1")])
        b=MemoryItem(kind="project",title="只读失效根因定位",body="USB 测试机 GPO 异常",project="DLP终端",origins=["Codex"],evidence=[Evidence(message_id="u2")])
        out=consolidate([a,b])
        self.assertEqual(len(out),1)
        self.assertEqual(set(out[0].origins),{"Pi","Codex"})

    def test_base64_run_id_candidate_merges_under_canonical_feature_name(self):
        run="feature-2026-11-23T17-08-12-303"
        model_item=MemoryItem(kind="project",title="复杂需求工作流已完成",body=f"运行 {run} SUCCEEDED",project="DLP终端",origins=["Codex"],evidence=[Evidence(message_id="m1")])
        anchored=MemoryItem(kind="project",title="Base64UrlCodec：进展",body=f"{run} 编译通过",project="DLP终端",origins=["Codex"],evidence=[Evidence(message_id="m2")])
        out=consolidate([model_item,anchored])
        self.assertEqual(len(out),1)
        self.assertIn("Base64UrlCodec",out[0].title)

    def test_llm_reduce_only_receives_same_topic_cluster(self):
        from unittest.mock import patch
        from knowkeep_oss import model_adapter
        retry1=MemoryItem(kind="project",title="call_pi 429 retry",body="429 retry",project="feishu_knowledge_bot",evidence=[Evidence(message_id="a")])
        retry2=MemoryItem(kind="project",title="feishu bot 429 重试",body="服务端 429",project="feishu_knowledge_bot",evidence=[Evidence(message_id="b")])
        migration=MemoryItem(kind="project",title="飞书机器人迁移 pi-pipe 架构",body="删除直连模型",project="feishu_knowledge_bot",evidence=[Evidence(message_id="c")])
        calls=[]
        def fake_call(prompt,model,**kwargs):
            calls.append(prompt)
            return '{"items":[]}'
        with patch.object(model_adapter,"pi_available",return_value=True), patch.object(model_adapter,"_call_pi",side_effect=fake_call):
            out=model_adapter.reduce_with_pi([retry1,retry2,migration],no_cache=True)
        self.assertEqual(len(calls),1)
        self.assertEqual(len(out),3)
        self.assertNotIn("飞书机器人迁移",calls[0])

    def test_structured_render_has_complete_sections_and_excludes_tool_dumps(self):
        item=MemoryItem(kind="project",title="Base64UrlCodec：进展",slug_title="Base64UrlCodec工作流端到端交付",
            project="DLP终端",description="用户要求完成 Base64UrlCodec 工作流并交付可验证结果。",
            final_solution="最终采用端到端工作流完成实现与验证。",rejected_solutions="未见否决记录",
            progress="实现已完成，验证结果以关联会话消息为准。",evidence=[
                Evidence(message_id="u1",timestamp="2026-11-24T01:00:00Z",quote="请完成 Base64UrlCodec 工作流交付。",role="user"),
                Evidence(message_id="t1",timestamp="2026-11-24T01:10:00Z",quote="FullName Length"*100,role="tool")],
            origins=["Codex"],session_ids=["session-1"])
        text=render_candidate(item,"2026-11-24")
        for section in ("问题描述","问题方案","问题进展","来源与已有知识对比","最终方案","否决方案"):
            self.assertIn(section,text)
        self.assertIn("u1",text)
        self.assertNotIn("FullName",text)
        self.assertTrue(text.endswith("\n"))

    def test_knowledge_and_preference_render_all_required_fields(self):
        evidence=Evidence(message_id="u2",timestamp="2026-11-24T02:00:00Z",quote="以后都请先运行单元测试。",role="user")
        knowledge=MemoryItem(kind="knowledge",title="Windows 解码问题",slug_title="Windows subprocess GBK 解码问题",
            question="为什么 Windows 子进程输出会解码失败？",answer="默认区域编码与子进程 UTF-8 输出不一致时会解码失败。",
            evidence=[evidence],origins=["Codex"],session_ids=["session-2"])
        preference=MemoryItem(kind="preference",title="测试执行规则",topic="测试执行规则",preference="修改后运行单元测试并报告结果。",
            scope="通用；适用于代码修改任务。",uncertainty="用户使用了明确长期规则表述。",
            generalization_proof="明确长期规则",evidence=[evidence],origins=["Codex"],session_ids=["session-2"])
        knowledge_md=render_candidate(knowledge,"2026-11-24")
        preference_md=render_candidate(preference,"2026-11-24")
        for field in ("问题","解答","来源"):
            self.assertIn(field,knowledge_md)
        for field in ("主题","偏好","适用","来源"):
            self.assertIn(field,preference_md)
        self.assertNotIn("不确定性",preference_md)
        self.assertNotIn("待确认",preference_md)
        self.assertIn("以后都请先运行单元测试。",preference_md)

    def test_approved_preferences_are_archived_without_publishing(self):
        import run_oss_capture as runner
        with tempfile.TemporaryDirectory() as temp:
            vault=Path(temp)
            review=vault/"10-待审核"; review.mkdir(parents=True)
            general=review/"preference-001-general.md"
            general.write_text("---\nstatus: 审核通过\nkind: preference\n---\n# 个人偏好：备份规则\n\n- **主题**：备份规则\n- **偏好**：修改前保留备份。\n- **范围**：通用；适用于代码修改。\n",encoding="utf-8")
            explicit=review/"preference-002-explicit.md"
            explicit.write_text("---\nstatus: 审核通过\nkind: preference\npublish_to_pi: true\n---\n# 个人偏好：提交规则\n\n- **主题**：提交规则\n- **偏好**：提交前确认变更。\n- **范围**：Git 操作。\n",encoding="utf-8")
            replace=review/"preference-003-migration.md"
            replace.write_text("---\nstatus: 审核通过\nkind: preference\nmerge_mode: replace\npublish_to_pi: true\n---\n# 个人偏好：旧规则\n\n- **主题**：旧规则\n- **偏好**：迁移内容。\n- **范围**：通用。\n",encoding="utf-8")
            with patch("sync_pi_rules.cmd_publish") as publish:
                self.assertEqual(runner.apply_approved_oss_candidates(vault),3)
            publish.assert_not_called()
            preference_files=sorted(p.relative_to(vault).as_posix() for p in (vault/"01-个人偏好").glob("*.md"))
            self.assertEqual(preference_files,["01-个人偏好/编码与交付.md"])
            self.assertIn("备份规则",(vault/"01-个人偏好/编码与交付.md").read_text(encoding="utf-8"))
            self.assertFalse((vault/"Pi协作规则.md").exists())
            self.assertFalse((vault/"AGENTS.md").exists())

    def test_preference_routing_is_locked_across_offline_llm_and_archive(self):
        from knowkeep_oss.extractor import PREFERENCE_BUCKETS, route_preference_target
        from knowkeep_oss import model_adapter
        import run_oss_capture as runner
        with tempfile.TemporaryDirectory() as temp:
            vault=Path(temp)
            for rel in PREFERENCE_BUCKETS:
                target=vault/rel; target.parent.mkdir(parents=True,exist_ok=True); target.write_text("# 固定桶\n",encoding="utf-8")
            cases=[("Git与并行开发","Git 分支 worktree 并行",PREFERENCE_BUCKETS[0]),
                   ("ITC黑盒验收","ITC 黑盒验收和虚机测试",PREFERENCE_BUCKETS[1]),
                   ("沟通与分析","用户提问逐条回答并做根因分析",PREFERENCE_BUCKETS[2]),
                   ("知识库管理","Obsidian 知识库归档和文档模板",PREFERENCE_BUCKETS[3]),
                   ("学习方法","阅读复杂源码前先做最小实现",PREFERENCE_BUCKETS[4])]
            for title,body,want in cases:
                item=MemoryItem(kind="preference",title=title,body=body,preference=body,generalization_proof="长期规则")
                self.assertEqual(route_preference_target(item),want)
                offline=compare_existing([item],VaultIndex(vault))[0]
                self.assertEqual((offline.target_note,offline.action.value),(want,"UPDATE"))
                with patch.object(model_adapter,"pi_available",return_value=True), patch.object(model_adapter,"_call_model_json",return_value=({"items":[{"idx":0,"action":"ADD","target_note":"01-个人偏好/错误碎片.md","reason":"wrong"}]},"pi")):
                    compared=model_adapter.compare_with_llm([item],vault,no_cache=True)[0]
                self.assertEqual((compared.target_note,getattr(compared.action,"value",compared.action)),(want,"UPDATE"))
                review=vault/"10-待审核"; review.mkdir(exist_ok=True)
                candidate=review/f"{title}.md"
                candidate.write_text(f"---\nstatus: 审核通过\nkind: preference\ntarget_note: 01-个人偏好/错误碎片.md\n---\n# {title}\n\n{body}\n",encoding="utf-8")
                runner.apply_approved_oss_candidates(vault,use_llm=False)
                self.assertFalse((vault/"01-个人偏好/错误碎片.md").exists())
            self.assertEqual(sorted(p.relative_to(vault).as_posix() for p in (vault/"01-个人偏好").glob("*.md")),sorted(PREFERENCE_BUCKETS))

    def test_three_classification_migration_inputs_route_to_three_category_notes(self):
        with tempfile.TemporaryDirectory() as temp:
            vault=Path(temp)
            (vault/"02-主题知识").mkdir(parents=True)
            (vault/"02-主题知识/Orca 接入 Antigravity.md").write_text("# Orca 接入 Antigravity\n",encoding="utf-8")
            project=vault/"03-项目/个人知识沉淀/个人知识沉淀.md"
            project.parent.mkdir(parents=True)
            project.write_text("# 个人知识沉淀\n",encoding="utf-8")
            inputs=[
                ("Orca 多 Agent 编排", "使用 Orca 编排 Antigravity Coordinator 与 Codex、Pi Workers。"),
                ("Pi 会话自分析与知识分类", "知识沉淀项目采用 pi --no-session，并将知识分为偏好、主题知识、项目。"),
                ("知识采集与增量提炼", "知识采集项目共用 baseline_at 与 file_watermarks，并使用 Markdown 收件箱。"),
            ]
            routed=[]
            for i,(title,body) in enumerate(inputs):
                session=Session(session_id=f"md-{i}",title=title,origin="Markdown",
                    messages=[Evidence(message_id=f"md-{i}-1",quote=body,role="assistant")])
                items=compare_existing(extract_session(session),VaultIndex(vault))
                self.assertEqual(len(items),1)
                routed.append(items[0])
            self.assertEqual(routed[0].kind,"knowledge")
            self.assertEqual(routed[0].related_note_paths,["02-主题知识/Orca 接入 Antigravity.md"])
            for item in routed[1:]:
                self.assertEqual(item.kind,"project")
                self.assertEqual(item.project,"个人知识沉淀")
                self.assertEqual(item.related_note_paths,["03-项目/个人知识沉淀/个人知识沉淀.md"])
            review=vault/"10-待审核"; review.mkdir(parents=True)
            for i,item in enumerate(routed):
                candidate=render_candidate(item,"2026-11-25").replace("status: 待审核","status: 审核通过")
                candidate_path=review/f"stage5-{i}.md"
                candidate_path.write_text(candidate,encoding="utf-8")
            import run_oss_capture as runner
            self.assertEqual(runner.apply_approved_oss_candidates(vault,use_llm=False),3)
            self.assertFalse(list(review.glob("stage5-*.md")))
            self.assertIn("Orca 多 Agent 编排",(vault/"02-主题知识/Orca 接入 Antigravity.md").read_text(encoding="utf-8"))
            weekly_text="\n".join(p.read_text(encoding="utf-8") for p in (vault/"03-项目"/"个人知识沉淀").glob("项目周报-*.md"))
            self.assertIn("Pi 会话自分析与知识分类",weekly_text)
            self.assertIn("知识采集与增量提炼",weekly_text)

    def test_call_pi_closes_stdin_to_prevent_ps1_hang(self):
        import subprocess
        from unittest.mock import MagicMock, patch
        from knowkeep_oss import model_adapter
        with tempfile.TemporaryDirectory() as temp:
            pi_cmd=Path(temp)/"pi.cmd"
            pi_ps1=Path(temp)/"pi.ps1"
            pi_cmd.write_text("",encoding="utf-8")
            pi_ps1.write_text("",encoding="utf-8")
            with patch("knowkeep_oss.model_adapter.shutil.which",return_value=str(pi_cmd)), \
                 patch("knowkeep_oss.model_adapter.subprocess.run",return_value=MagicMock(returncode=0,stdout="ok",stderr="")) as run_mock:
                out=model_adapter._call_pi("hello","csbu/glm-5.3-flash")
                self.assertEqual(out,"ok")
                self.assertEqual(run_mock.call_args.kwargs.get("stdin"),subprocess.DEVNULL)
                kwargs=run_mock.call_args.kwargs
                self.assertEqual(kwargs["creationflags"] & subprocess.CREATE_NO_WINDOW,subprocess.CREATE_NO_WINDOW)
                self.assertTrue(kwargs["startupinfo"].dwFlags & subprocess.STARTF_USESHOWWINDOW)
                self.assertEqual(kwargs["startupinfo"].wShowWindow,subprocess.SW_HIDE)
                self.assertIn("--tools",run_mock.call_args.args[0])
                self.assertEqual(run_mock.call_args.args[0][run_mock.call_args.args[0].index("--tools")+1],"read,grep,find,ls")

    @unittest.skipUnless(__import__("os").name == "nt", "Windows process flags only")
    def test_call_codex_uses_hidden_windows_process_options(self):
        import subprocess
        from unittest.mock import MagicMock, patch
        from knowkeep_oss import model_adapter
        with tempfile.TemporaryDirectory() as temp:
            codex_cmd=Path(temp)/"codex.exe"
            codex_cmd.write_text("",encoding="utf-8")
            def fake_run(cmd, **kwargs):
                Path(cmd[cmd.index("-o")+1]).write_text('{"items":[]}',encoding="utf-8")
                return MagicMock(returncode=0,stdout="",stderr="")
            with (patch("knowkeep_oss.model_adapter.shutil.which",return_value=str(codex_cmd)),
                  patch("knowkeep_oss.model_adapter.subprocess.run",side_effect=fake_run) as run_mock):
                self.assertEqual(model_adapter._call_codex("hello"),'{"items":[]}')
                kwargs=run_mock.call_args.kwargs
                self.assertEqual(kwargs["creationflags"] & subprocess.CREATE_NO_WINDOW,subprocess.CREATE_NO_WINDOW)
                self.assertTrue(kwargs["startupinfo"].dwFlags & subprocess.STARTF_USESHOWWINDOW)
                self.assertEqual(kwargs["startupinfo"].wShowWindow,subprocess.SW_HIDE)

    def test_offline_merge_keeps_ai_retrieval_at_bottom(self):
        import run_oss_capture as runner
        with tempfile.TemporaryDirectory() as temp:
            vault = Path(temp)
            pref_dir = vault / "01-个人偏好"
            pref_dir.mkdir(parents=True)
            target = pref_dir / "编码与交付.md"
            target.write_text(
                "# 个人偏好：编码与交付\n\n- **偏好**：已有规范。\n\n---\n\n## AI 检索与来源（人审可略过）\n- **来源**：旧会话\n",
                encoding="utf-8",
            )
            review = vault / "10-待审核"
            review.mkdir(parents=True)
            (review / "cand1.md").write_text(
                "---\ndate: 2026-11-30\nstatus: 审核通过\nkind: preference\ntarget_note: 01-个人偏好/编码与交付.md\n---\n\n"
                "# 个人偏好：新增规则\n\n- **偏好**：新规范内容。\n\n---\n\n## AI 检索与来源（人审可略过）\n- **来源**：新会话\n",
                encoding="utf-8",
            )
            self.assertEqual(runner.apply_approved_oss_candidates(vault, use_llm=False), 1)
            merged = target.read_text(encoding="utf-8")
            self.assertEqual(merged.count("## AI 检索与来源（人审可略过）"), 1)
            self.assertLess(merged.index("新规范内容"), merged.index("## AI 检索与来源（人审可略过）"))
            self.assertLess(merged.index("旧会话"), merged.index("新会话"))


if __name__=="__main__": unittest.main()
