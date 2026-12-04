#!/usr/bin/env python
"""Run the isolated KnowKeep OSS capture pipeline."""
import argparse
import importlib.util
import json
import subprocess
import sys
import re
import time
import os
from typing import Optional
from datetime import date, datetime, timedelta
from pathlib import Path

from knowkeep_oss import config
from knowkeep_oss.schemas import Session

_LAST_OFFLINE_FALLBACKS=0

def _hidden_subprocess_kwargs(existing_flags: int = 0) -> dict:
    """Hide subprocess windows for background pipeline operations on Windows."""
    if os.name != "nt":
        return {"creationflags": existing_flags} if existing_flags else {}
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = subprocess.SW_HIDE
    return {"creationflags": existing_flags | subprocess.CREATE_NO_WINDOW,
            "startupinfo": startupinfo}


def _slice_incremental_session(session: Session, wm: Optional[dict]) -> tuple[Optional[Session], int]:
    """Return only messages after a session cursor, with up to two dialogue turns for context."""
    if not wm or not wm.get("last_ts"):
        return session, 0
    last_ts=str(wm["last_ts"])
    same_ts_last_id=wm.get("last_message_id")
    start=None
    for index,message in enumerate(session.messages):
        timestamp=message.timestamp or ""
        if timestamp > last_ts:
            start=index
            break
        if timestamp == last_ts and same_ts_last_id and message.message_id == same_ts_last_id:
            start=index+1
            break
    if start is None or start >= len(session.messages):
        return None, 0
    new_msgs=session.messages[start:]
    prefix=[m for m in session.messages[:start] if m.role in ("user","assistant")][-2:]
    return session.model_copy(update={"messages":prefix+new_msgs}),len(prefix)


def ensure_dependencies():
    missing=[package for module,package in config.DEPENDENCIES.items() if importlib.util.find_spec(module) is None]
    try:
        import pydantic
        if int(pydantic.VERSION.split(".",1)[0])<2: missing.append("pydantic>=2")
    except (ImportError,AttributeError,ValueError):
        if "pydantic" not in missing: missing.append("pydantic>=2")
    if missing:
        subprocess.check_call([sys.executable,"-m","pip","install",*missing],**_hidden_subprocess_kwargs())


def main(argv=None):
    global _LAST_OFFLINE_FALLBACKS
    _LAST_OFFLINE_FALLBACKS=0
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db",type=Path,default=config.DB_PATH)
    parser.add_argument("--session-dir",action="append",type=Path,default=[],help="directory containing Pi/Codex JSONL sessions; repeatable")
    parser.add_argument("--vault",type=Path,default=config.VAULT)
    parser.add_argument("--output-dir", "--preview-dir",dest="output_dir",type=Path,default=config.ROOT/"obsidian_preview_oss")
    parser.add_argument("--since",help="ISO date/time lower bound")
    parser.add_argument("--until",help="ISO date/time exclusive upper bound")
    parser.add_argument("--dry-run",action="store_true",help="do not write independent state")
    parser.add_argument("--write-vault",action="store_true",help="write review candidates under Vault/10-待审核")
    parser.add_argument("--apply-approved",action="store_true",help="archive candidate files marked status: 审核通过")
    parser.add_argument("--no-install",action="store_true",help="do not install missing pure-Python libraries")
    parser.add_argument("--no-llm",action="store_true",help="use the deterministic offline extractor")
    parser.add_argument("--model",default="csbu/glm-5.3-flash",help="Pi CLI model for whole-session extraction")
    parser.add_argument("--no-cache",action="store_true",help="force fresh model extraction and reduction")
    args=parser.parse_args(argv)
    if not args.no_install: ensure_dependencies()
    from knowkeep_oss.session_loader import load_sqlite,load_jsonl
    from knowkeep_oss.extractor import extract_session,consolidate,compare_existing
    from knowkeep_oss.model_adapter import extract_with_pi,reduce_with_pi,compare_with_llm
    from knowkeep_oss.vault_store import VaultIndex,render_candidate,clean_body,parse_markdown,write_weekly_project_items,rollover_weekly_project_docs,list_known_projects
    session_dirs=args.session_dir or [Path.home()/".pi"/"agent"/"sessions",Path.home()/".codex"/"sessions"]
    state_data={}
    if not args.dry_run and config.STATE_PATH.is_file():
        try:
            state_data=json.loads(config.STATE_PATH.read_text(encoding="utf-8"))
        except (OSError,ValueError):
            state_data={}
    known_files=dict(state_data.get("file_watermarks") or {})
    session_watermarks=dict(state_data.get("session_watermarks") or {})
    paths=[]; current_watermarks={}; antigravity_dir=Path.home()/".gemini"/"antigravity"/"brain"
    antigravity_baseline=state_data.get("antigravity_baseline_at")
    try:
        baseline_epoch=datetime.fromisoformat(antigravity_baseline).timestamp() if antigravity_baseline else None
    except (TypeError,ValueError,OverflowError): baseline_epoch=None
    cutoff_day=(date.today()-timedelta(days=3)).isoformat()
    for directory in session_dirs:
        if directory.exists():
            for p in sorted(directory.rglob("*.jsonl")):
                try:
                    st=p.stat()
                except OSError:
                    continue
                modified_day=datetime.fromtimestamp(st.st_mtime).date().isoformat()
                sig={"size":st.st_size,"mtime_ns":st.st_mtime_ns}
                key=str(p.resolve())
                if modified_day<cutoff_day: continue
                if not args.dry_run and not args.session_dir and known_files.get(key)==sig:
                    continue
                paths.append(p)
                current_watermarks[key]=sig
    if not args.session_dir and antigravity_dir.exists():
        for p in sorted(antigravity_dir.glob("*/.system_generated/logs/transcript.jsonl")):
            try: st=p.stat()
            except OSError: continue
            sig={"size":st.st_size,"mtime_ns":st.st_mtime_ns}; key=str(p.resolve())
            changed=known_files.get(key)!=sig
            if baseline_epoch is None or st.st_mtime>baseline_epoch or changed:
                paths.append(p); current_watermarks[key]=sig
    sessions=load_jsonl(paths) if (paths or not args.session_dir) else load_sqlite(args.db,args.since,args.until)
    if not paths and args.session_dir:
        sessions=load_sqlite(args.db,args.since,args.until)
    current_week_value=date.today().isocalendar()
    current_week=f"{current_week_value.year}-W{current_week_value.week:02d}"
    if not args.dry_run or args.write_vault:
        rollover_weekly_project_docs(args.vault,current_week)
    index=VaultIndex(args.vault)
    known_projects=list_known_projects(args.vault)
    started=time.monotonic(); extracted=[]; latest_cursors={}
    print(f"[knowkeep-oss] 发现 {len(sessions)} 个待处理会话，开始提炼...",flush=True)
    for session in sessions:
        if session.messages:
            latest=max(enumerate(session.messages),key=lambda pair:(pair[1].timestamp or "",pair[0]))[1]
            latest_cursors[session.session_id]={"last_ts":latest.timestamp or "","last_message_id":latest.message_id}
    for number,session in enumerate(sessions,1):
        processing_session=session
        prefix_count=0
        if not args.session_dir:
            processing_session,prefix_count=_slice_incremental_session(session,session_watermarks.get(session.session_id))
            if processing_session is None:
                continue
        from knowkeep_oss.model_adapter import extraction_cache_hit
        cache_hit=not args.no_cache and extraction_cache_hit(processing_session,args.model,prefix_count=prefix_count,known_projects=known_projects)
        suffix=" [缓存命中]" if cache_hit else ""
        print(f"[knowkeep-oss] [{number}/{len(sessions)}] 正在分析 {session.origin} 会话 {session.session_id} ({session.title})...{suffix}",flush=True)
        if args.no_llm:
            _LAST_OFFLINE_FALLBACKS+=1
            offline_session=processing_session
            if prefix_count:
                offline_session=session.model_copy(update={"messages":processing_session.messages[prefix_count:]})
            extracted.extend(extract_session(offline_session)); continue
        try:
            model_items=extract_with_pi(processing_session,args.model,no_cache=args.no_cache,prefix_count=prefix_count,known_projects=known_projects)
        except Exception as exc:
            print(f"[knowkeep-oss] 模型提炼失败，改用离线提炼：{session.session_id}: {exc}",file=sys.stderr,flush=True)
            model_items=None
        if model_items is None:
            _LAST_OFFLINE_FALLBACKS+=1
            offline_session=processing_session
            if prefix_count:
                offline_session=session.model_copy(update={"messages":processing_session.messages[prefix_count:]})
            extracted.extend(extract_session(offline_session))
        else:
            extracted.extend(model_items)
    items=None
    if not args.no_llm:
        from knowkeep_oss.model_adapter import reduction_cache_hit
        reduce_cached=not args.no_cache and reduction_cache_hit(extracted,args.model,known_projects=known_projects)
        reduce_status=" [缓存命中]" if reduce_cached else ""
        print(f"[knowkeep-oss] 正在执行跨会话同主题归并 (Reduce)...{reduce_status}",flush=True)
        try:
            reduced=reduce_with_pi(extracted,args.model,no_cache=args.no_cache,known_projects=known_projects)
            if reduced is not None: extracted=reduced
        except Exception as exc:
            print(f"[knowkeep-oss] 跨会话归并失败，保留分会话结果：{exc}",file=sys.stderr,flush=True)
    items=consolidate(extracted)
    compare_existing(items,index)
    if not args.no_llm:
        llm_compared=compare_with_llm(items,args.vault,args.model,no_cache=args.no_cache,known_projects=known_projects)
        if llm_compared is not None:
            items=llm_compared
        else:
            from knowkeep_oss.model_adapter import _mark_fuzzy_unknown_projects
            _mark_fuzzy_unknown_projects(items,known_projects)
    else:
        from knowkeep_oss.model_adapter import _mark_fuzzy_unknown_projects
        _mark_fuzzy_unknown_projects(items,known_projects)
    out=args.output_dir; out.mkdir(parents=True,exist_ok=True)
    for stale in out.glob("*.md"):
        stale.unlink()
    today=date.today().isoformat(); candidates=[]; weekly_items={}
    for i,item in enumerate(items,1):
        if str(getattr(item.action,"value",item.action))=="NOOP":
            print(f"[knowkeep-oss] 跳过重复条目：{item.slug_title or item.title}",flush=True)
            continue
        safe_title=re.sub(r'[<>:"/\\|?*\n\r]+','_',item.slug_title or item.title).strip(" ._") or "candidate"
        filename=f"{item.kind}-{i:03d}-{safe_title}.md"
        target=out/filename; content=render_candidate(item,today)
        target.write_text(content,encoding="utf-8"); candidates.append(target)
        if args.write_vault:
            if item.kind == "project" and not (getattr(item,"needs_project_review",False) or item.comparison_decision=="REVIEW"):
                dates=[e.timestamp[:10] for e in item.evidence if e.timestamp and re.match(r"^\d{4}-\d{2}-\d{2}",e.timestamp)]
                ref_date=max(dates) if dates else today
                weekly_items.setdefault(ref_date,[]).append(item)
            else:
                review=args.vault/"10-待审核"; review.mkdir(parents=True,exist_ok=True)
                if _review_candidate_exists(review,item,content):
                    print(f"[knowkeep-oss] 跳过重复待审核条目：{item.slug_title or item.title}",flush=True)
                    continue
                vault_name=f"{item.kind}-{today}-{i:03d}-{safe_title}.md"
                (review/vault_name).write_text(content,encoding="utf-8")
    for ref_date, project_items in weekly_items.items():
        write_weekly_project_items(args.vault,project_items,ref_date,current_week=current_week)
    if args.apply_approved:
        apply_approved_oss_candidates(args.vault,use_llm=not args.no_llm,model=args.model)
    elif args.write_vault or not args.dry_run:
        from knowkeep_oss.vault_store import update_vault_index
        update_vault_index(args.vault)
    if not args.dry_run:
        config.STATE_PATH.parent.mkdir(parents=True,exist_ok=True)
        known_files.update(current_watermarks)
        session_watermarks.update(latest_cursors)
        now_iso=datetime.now().astimezone().isoformat(timespec="seconds")
        config.STATE_PATH.write_text(json.dumps({
            "last_run_date":today,
            "last_full_batch_completed_at":now_iso,
            "sessions":[s.session_id for s in sessions],
            "file_watermarks":known_files,
            "session_watermarks":session_watermarks,
            "antigravity_baseline_at":now_iso,
        },ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(f"[knowkeep-oss] 写出完成：{len(candidates)} 篇候选文档，耗时 {time.monotonic()-started:.1f} 秒，目录 {out}",flush=True)
    return 0


def _review_candidate_exists(review: Path, item, candidate_text: str) -> bool:
    from difflib import SequenceMatcher
    from knowkeep_oss.vault_store import parse_markdown
    title=(item.slug_title or item.title or "").casefold().strip()
    target=str(getattr(item,"target_note",None) or "").replace("\\","/").strip()
    for path in review.glob("*.md"):
        try:
            old=path.read_text(encoding="utf-8-sig")
        except (OSError,UnicodeError):
            continue
        meta,body,_=parse_markdown(old)
        if meta.get("kind") != item.kind:
            continue
        old_target=str(meta.get("target_note") or "").replace("\\","/").strip()
        if target and old_target == target:
            return True
        heading=re.search(r"(?m)^#\s+(.+)$",body)
        old_title=(heading.group(1) if heading else path.stem).casefold().strip()
        if title and (title in old_title or old_title in title or SequenceMatcher(None,title,old_title).ratio() >= 0.90):
            return True
    return False


def apply_approved_oss_candidates(vault: Path, use_llm: bool = True, model: str = "csbu/glm-5.3-flash") -> int:
    from knowkeep_oss.vault_store import clean_body, parse_markdown, update_vault_index, write_weekly_project_items
    from knowkeep_oss.schemas import MemoryItem
    from knowkeep_oss.extractor import route_preference_target
    review=vault/"10-待审核"
    applied=0
    for path in sorted(review.glob("*.md")) if review.exists() else []:
        try: raw_text=path.read_text(encoding="utf-8-sig")
        except OSError: continue
        meta,body,_=parse_markdown(raw_text)
        if meta.get("status")!="审核通过" or "kind" not in meta: continue
        # Strip review-only blockquote lines (> **知识库对比**：..., > **本次新增/变更**：...)
        lines=[line for line in body.splitlines() if not line.strip().startswith(("> **知识库对比**", "> **本次新增/变更**"))]
        clean="\n".join(lines).strip()
        clean=re.sub(r"\n{3,}","\n\n",clean)
        target_rel=str(meta.get("target_note") or "").strip()
        mode=str(meta.get("merge_mode") or "append").strip()
        kind=meta.get("kind","project")
        if kind == "project":
            project=str(meta.get("project") or "").strip()
            if not project:
                continue
            def section(*names):
                for name in names:
                    match=re.search(rf"(?ms)^#{{2,4}}\s+(?:\d+\.\s*)?{re.escape(name)}\s*\n(.*?)(?=^#{{1,4}}\s|^---\s*$|\Z)",clean)
                    if match:
                        return re.sub(r"(?m)^>\s*", "", match.group(1)).strip()
                return ""
            heading=re.search(r"(?m)^#\s+(.+)$",clean)
            title=(heading.group(1).strip() if heading else path.stem)
            title=re.sub(rf"^{re.escape(project)}[：:]\s*", "", title)
            item=MemoryItem(kind="project",project=project,title=title,slug_title=title,
                description=section("问题描述"),final_solution=section("最终方案"),
                rejected_solutions=section("否决方案"),progress=section("问题进展"),
                delivery_status=str(meta.get("delivery_status") or ""),ai_context="")
            ref_date=str(meta.get("date") or date.today().isoformat())[:10]
            write_weekly_project_items(vault,[item],ref_date)
            path.unlink(missing_ok=True)
            applied+=1
            continue
        if kind == "preference":
            # Preference archives always land in one of the five canonical buckets.
            target_rel=route_preference_target(type("PreferenceRoute", (), {
                "title": path.stem, "slug_title": path.stem, "topic": meta.get("topic", ""),
                "preference": meta.get("preference", ""), "body": clean, "scope": meta.get("scope", "")
            })())
            mode="append"
        rejected_section = None
        if kind == "project_context":
            project=str(meta.get("project") or "").strip()
            if not project:
                title=re.search(r"(?m)^#\s+(.+?)\s+-\s+项目上下文\s*$",clean) or re.search(r"(?m)^#\s+项目上下文：(.+?)\s*$",clean)
                project=title.group(1).strip() if title else path.stem
            project=re.sub(r'[<>:"/\\|?*\n\r]+','_',project).strip(" ._") or path.stem
            rejected_match=re.search(r"(?ms)^## 已否决方案(?:（将同步至否决项\.md）)?\s*\n(.*?)(?=^## |^---\s*$|\Z)",clean)
            rejected_section=(rejected_match.group(1).strip() if rejected_match else str(meta.get("rejected_solutions") or "").strip())
            if rejected_match:
                clean=(clean[:rejected_match.start()]+clean[rejected_match.end():]).strip()
                clean=re.sub(r"\n{3,}","\n\n",clean)
            clean=re.sub(r"(?m)^#\s+(?:项目上下文：.+?|.+?\s+-\s+项目上下文)\s*$",f"# {project} - 项目上下文",clean,count=1)
            target_rel=f"03-项目/项目上下文/{project}/项目上下文.md"
            dest=vault/target_rel
        elif kind == "preference":
            dest=vault/target_rel
        elif target_rel:
            dest=vault/target_rel
        else:
            folder={"preference":"01-个人偏好","knowledge":"02-主题知识","idea":"03-项目","project":"03-项目"}.get(kind,"03-项目")
            stem_title=re.sub(r"^(?:project|knowledge|preference|idea)-(?:\d{4}-\d{2}-\d{2}-)?\d{3}-","",path.stem) or path.stem
            dest_name=(meta.get("project") or stem_title) if kind=="project" else stem_title
            dest_name=re.sub(r'[<>:"/\\|?*\n\r]+','_',str(dest_name)).strip(" ._") or path.stem
            dest=vault/folder/(dest_name+".md")
        dest.parent.mkdir(parents=True,exist_ok=True)
        if mode=="replace" or not dest.exists() or dest.stat().st_size==0:
            dest.write_text(clean+"\n",encoding="utf-8")
        else:
            merged=None
            if use_llm:
                from knowkeep_oss.model_adapter import merge_note_with_llm
                merged=merge_note_with_llm(dest.read_text(encoding="utf-8"),clean,target_rel or str(dest.relative_to(vault)),model=model)
            if merged:
                if kind == "project_context":
                    merged=re.sub(r"(?ms)^## 已否决方案(?:（将同步至否决项\.md）)?\s*\n.*?(?=^## |^---\s*$|\Z)","",merged)
                    merged=re.sub(r"(?m)^#\s+.*?(?:项目上下文：|\s+-\s+项目上下文).*?$",f"# {project} - 项目上下文",merged,count=1)
                dest.write_text(merged.rstrip()+"\n",encoding="utf-8")
            else:
                sep = "\n\n" if kind == "preference" else "\n\n---\n\n"
                merged_offline = _merge_with_ai_section_at_end(dest.read_text(encoding="utf-8"), clean, human_sep=sep)
                dest.write_text(merged_offline, encoding="utf-8")
        if kind == "project_context":
            rejected=rejected_section or ""
            rejected=re.sub(r"(?m)^>\s*", "", rejected).strip()
            normalized=re.sub(r"[。！!\s]", "", rejected)
            if rejected and normalized not in {"未见否决方案","未见否决方案记录","未见否决记录","无"}:
                veto_rel=f"03-项目/项目上下文/{project}/否决项.md"
                veto=vault/veto_rel
                veto.parent.mkdir(parents=True,exist_ok=True)
                entries=_format_veto_entries(rejected)
                veto_content=f"# {project} - 否决项\n\n{entries}\n\n---\n\n## AI 检索与来源（人审可略过）\n来源：[[项目上下文]]。\n"
                if not veto.exists() or veto.stat().st_size==0:
                    veto.write_text(veto_content,encoding="utf-8")
                else:
                    merged=None
                    if use_llm:
                        from knowkeep_oss.model_adapter import merge_note_with_llm
                        merged=merge_note_with_llm(veto.read_text(encoding="utf-8"),veto_content,veto_rel,model=model)
                    if merged:
                        merged=re.sub(r"(?m)^#\s+.*?(?:否决项[:：]|\s+-\s+否决项).*?$",f"# {project} - 否决项",merged,count=1)
                        veto.write_text(merged.rstrip()+"\n",encoding="utf-8")
                    else:
                        with veto.open("a",encoding="utf-8") as f: f.write(f"\n\n{entries}\n")
        path.unlink(missing_ok=True)
        applied+=1
    update_vault_index(vault)
    return applied


def _split_human_and_ai_section(text: str):
    """Split note markdown into (human_body, ai_retrieval_body) at the AI retrieval heading."""
    m = re.search(r"(?m)^## AI 检索与来源（人审可略过）\s*$", text or "")
    if not m:
        return (text or "").strip(), ""
    human = text[:m.start()].rstrip()
    human = re.sub(r"(?:\n|^)---\s*$", "", human).rstrip()
    ai = text[m.end():].strip()
    return human, ai


def _merge_with_ai_section_at_end(existing_text: str, candidate_text: str, human_sep: str = "\n\n---\n\n") -> str:
    """Merge candidate into existing note, keeping all human content first and AI retrieval at the bottom."""
    ex_human, ex_ai = _split_human_and_ai_section(existing_text)
    cand_demoted = re.sub(r"\A#\s+", "## ", (candidate_text or "").strip())
    ca_human, ca_ai = _split_human_and_ai_section(cand_demoted)
    human_parts = [p for p in (ex_human, ca_human) if p]
    out = human_sep.join(human_parts).rstrip()
    ai_parts = [p for p in (ex_ai, ca_ai) if p]
    if ai_parts:
        out += "\n\n---\n\n## AI 检索与来源（人审可略过）\n" + "\n".join(ai_parts)
    return out.rstrip() + "\n"


def _format_veto_entries(text: str) -> str:
    """Normalize review prose into the canonical numbered veto format."""
    raw=(text or "").strip()
    if not raw:
        return ""
    lines=[re.sub(r"^\s*(?:[-*+]\s+|\d+[.)、．]\s*)", "", line).strip() for line in raw.splitlines() if line.strip()]
    entries=[]
    for line in lines:
        line=re.sub(r"^\*\*(.*?)\*\*$",r"\1",line).strip()
        match=re.match(r"^(.+?)(?:\s*(?:——|—)\s*|\s*[:：]\s*|\s+因为\s+)(?:\s*否决原因\s*[:：]\s*)?(.+)$",line)
        if match:
            solution,cause=match.group(1).strip(" ：:，,。"),match.group(2).strip()
            cause=re.sub(r"^因为\s*", "", cause).strip()
            if solution and cause:
                entries.append(f"{len(entries)+1}. **{solution}**\n   - **否决原因**：{cause}")
                continue
        entries.append(f"{len(entries)+1}. {line}")
    return "\n\n".join(entries)


def run_daily_oss_capture() -> str:
    """Entry point invoked by sync_pi_rules.py daily-check."""
    rc=main(["--write-vault","--apply-approved","--no-install"])
    state={}
    if config.STATE_PATH.is_file():
        try: state=json.loads(config.STATE_PATH.read_text(encoding="utf-8"))
        except (OSError,ValueError): state={}
    count=len(state.get("sessions",[]))
    return f"KnowKeep OSS 处理完成（本批涉及 {count} 个会话，离线兜底={_LAST_OFFLINE_FALLBACKS}）。"


if __name__=="__main__": raise SystemExit(main())
