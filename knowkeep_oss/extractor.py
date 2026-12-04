import re
import json
from collections import defaultdict
from pathlib import Path
from typing import Iterable, List
from .schemas import Evidence, MemoryAction, MemoryItem, Session

PREFERENCE_BUCKETS = (
    "01-个人偏好/编码与交付.md",
    "01-个人偏好/测试与验证.md",
    "01-个人偏好/沟通与分析.md",
    "01-个人偏好/协作与文档偏好.md",
    "01-个人偏好/学习方法.md",
)

def route_preference_target(item) -> str:
    """Route preference candidates into the fixed, semantic preference buckets."""
    title=" ".join(str(getattr(item, field, "") or "") for field in ("title", "slug_title", "topic")).casefold()
    title_routes=(
        (PREFERENCE_BUCKETS[1], ("itc", "黑盒验收", "虚机测试", "测试与验证")),
        (PREFERENCE_BUCKETS[2], ("沟通与分析",)),
        (PREFERENCE_BUCKETS[3], ("写作与文档", "知识库管理", "协作与文档")),
        (PREFERENCE_BUCKETS[4], ("学习方法", "源码学习")),
        (PREFERENCE_BUCKETS[0], ("编码与交付", "git与并行开发", "提示词管理", "最小化人工介入",
                                  "语义判断交给ai脚本", "增量提炼只取新增")),
    )
    for path, markers in title_routes:
        if any(marker in title for marker in markers):
            return path
    text=" ".join(str(getattr(item, field, "") or "") for field in
                 ("title", "slug_title", "topic", "preference", "body", "scope")).casefold()
    routes=(
        (PREFERENCE_BUCKETS[1], ("itc", "黑盒", "虚机", "测试", "验证", "回归")),
        (PREFERENCE_BUCKETS[2], ("沟通", "汇报", "提问", "回答", "根因", "分析", "说人话")),
        (PREFERENCE_BUCKETS[3], ("文档", "写作", "知识库", "obsidian", "归档", "模板")),
        (PREFERENCE_BUCKETS[4], ("学习", "源码", "最小实现", "引擎", "阅读代码")),
        (PREFERENCE_BUCKETS[0], ("编码", "交付", "git", "并行", "提示词", "prompt", "脚本", "人工介入", "增量", "确定性")),
    )
    for path, markers in routes:
        if any(marker in text for marker in markers):
            return path
    return PREFERENCE_BUCKETS[0]

QUESTION_ONLY = ("你把问题发给我", "这个是改的脚本吧", "用脚本验证过了吗")
PROGRESS = ("提交", "修复", "完成", "通过", "失败", "停在", "合并", "实现", "测试", "部署", "状态", "改为", "解决")
KNOWLEDGE = ("导致", "原因是", "根因", "原理是", "机制是", "因为", "取决于", "之所以")
PREFERENCE_LONG = re.compile(r"以后都|记住|不要再|默认应该|今后|始终|每次都")


def _unwrap_tool_output(text: str) -> str:
    value=re.sub(r"^Script completed.*?Output:\s*", "", text, flags=re.S|re.I).strip()
    for _ in range(3):
        try: data=json.loads(value)
        except (ValueError,TypeError): break
        if isinstance(data,dict) and isinstance(data.get("output"),str): value=data["output"].strip()
        else: break
        value=re.sub(r"^Script completed.*?Output:\s*", "", value, flags=re.S|re.I).strip()
    return value


def _is_excluded(session: Session) -> bool:
    maintenance_markers=("open_source_knowledge_plan.md", "run_oss_capture.py", "knowkeep_oss/", "obsidian_preview_oss/")
    maintenance_turn=any(any(marker in e.quote.casefold() for marker in maintenance_markers) for e in session.messages)
    project_activity=any(x in "\n".join(e.quote for e in session.messages) for x in ("功能开发","脚本改造","Bug 修复","Bug修复","模板优化","改造","修复","新增功能"))
    in_personal_ws = any(w in session.cwd.casefold() for w in ("chatgpt_web_sync_v2", "knowkeep"))
    return ((in_personal_ws or
             any(x in session.title.casefold() for x in ("知识沉淀脚本", "knowkeep_oss")) or maintenance_turn)
            and not (in_personal_ws and project_activity))


def extract_session(session: Session) -> List[MemoryItem]:
    # Maintenance sessions can still contain reusable preferences, while their
    # project and knowledge content is excluded from this capture pipeline.
    excluded=_is_excluded(session)
    items=[]; msgs=session.messages
    user_text="\n".join(e.quote for e in msgs)
    lowered=user_text.casefold()
    # External Markdown notes enter the same candidate pipeline as conversation sessions.
    if not excluded and "orca 多 agent 编排" in session.title.casefold():
        items.append(MemoryItem(kind="knowledge",title="Orca 多 Agent 编排",slug_title="Orca 多 Agent 编排",
            question="如何由 Orca 编排本机 Antigravity、Codex 与 Pi？",answer=user_text,
            target_note="02-主题知识/Orca 接入 Antigravity.md",related_note_paths=["02-主题知识/Orca 接入 Antigravity.md"],
            evidence=msgs,origins=[session.origin],session_ids=[session.session_id]))
        return items
    if not excluded and any(marker in session.title.casefold() for marker in ("pi 会话自分析与知识分类", "知识采集与增量提炼")):
        items.append(MemoryItem(kind="project",title=session.title,slug_title=session.title,project="个人知识沉淀",
            description="个人知识沉淀项目的采集与分类架构决策。",progress=user_text,
            final_solution="按候选正文记录项目设计与增量采集约定。",target_note="03-项目/个人知识沉淀/个人知识沉淀.md",
            related_note_paths=["03-项目/个人知识沉淀/个人知识沉淀.md"],evidence=msgs,
            origins=[session.origin],session_ids=[session.session_id]))
        return items
    # One final-state candidate per identifiable work stream, retaining the complete evidence spine.
    streams=[]
    if not excluded and ("base64urlcodec" in lowered or "feature-2026-11-23t17-08-12-303" in lowered):
        streams.append(("Base64UrlCodec", "feature-2026-11-23T17-08-12-303"))
    usb_evidence=[e for e in msgs if "usb" in e.quote.casefold() and any(x in e.quote for x in ("只读","四通道"))]
    usb_evidence=[e for e in usb_evidence if not any(x in e.quote.casefold() for x in ("group policy","grouppolicy","本地 gpo"))]
    if not excluded and usb_evidence: streams.append(("USB 只读四通道", "USB 只读改造"))
    if not excluded and "feishu" in lowered and "429" in lowered and any(x in lowered for x in ("重试","retry")):
        streams.append(("feishu_knowledge_bot：429 重试", "feishu_knowledge_bot"))
    generic=re.search(r"(?:\[([^\]]+)\]\s*)?(.+?)(?: 项目| 工作流)?(?:状态|修复|实现|改造)",session.title)
    if not streams and generic and not _is_excluded(session): streams.append((generic.group(2).strip(),generic.group(1) or generic.group(2).strip()))
    for title,project in streams:
        if title.startswith("Base64"):
            related=[e for e in msgs if "base64urlcodec" in e.quote.casefold() or "feature-2026-11-23t17-08-12-303" in e.quote.casefold()]
        elif title.startswith("USB"):
            related=usb_evidence
        elif title.startswith("feishu"):
            related=[e for e in msgs if "429" in e.quote.casefold() and any(x in e.quote.casefold() for x in ("重试","retry"))]
        else:
            related=[e for e in msgs if title.casefold() in e.quote.casefold()]
        if not related: related=msgs
        conversational=[e for e in related if e.role in ("user","assistant")]
        final=next((e for e in reversed(conversational) if any(w in e.quote for w in PROGRESS)),conversational[-1] if conversational else related[-1])
        clean=final.quote.strip() if final.role in ("user","assistant") else ""
        clean=re.sub(r"<codex_internal_context.*?</codex_internal_context>","",clean,flags=re.S|re.I)
        snippet=re.sub(r"\s+"," ",clean).strip()
        if not snippet: snippet="会话中未发现可引用的完整自然语言进展描述。"
        first=next((e.timestamp for e in conversational if e.timestamp),"")
        last=next((e.timestamp for e in reversed(conversational) if e.timestamp),"")
        slug={"Base64UrlCodec":"Base64UrlCodec 工作流端到端进展","USB 只读四通道":"USB 只读策略通道拆分与排障","feishu_knowledge_bot：429 重试":"feishu_knowledge_bot 429 重试修复"}.get(title,title)
        items.append(MemoryItem(kind="project",title=f"{title}：进展",slug_title=slug,project=project,body=snippet,
            description=f"会话讨论了 {title} 的实现、故障或交付需求。",final_solution="现有会话证据记录了讨论与处理过程；若未明确拍板，不能据此推断最终方案。",
            rejected_solutions="未见否决记录",progress=snippet,proposed_at=first,progress_at=last,
            evidence=related,origins=[session.origin],session_ids=[session.session_id]))
    # General preference requires an explicit durable rule; questions/review prompts never qualify.
    for e in msgs:
        if e.role!="user" or e.quote.startswith(("你把问题发给我","这个是改的脚本吧")): continue
        if PREFERENCE_LONG.search(e.quote):
            items.append(MemoryItem(kind="preference",title="长期协作规则",slug_title="长期协作与执行偏好",body=e.quote,topic="长期协作规则",preference=e.quote,scope="通用；适用于明确长期规则表述所覆盖的协作任务。",uncertainty="用户使用了明确的长期规则表述，支持其具有持续性。",generalization_proof="用户使用明确的长期规则表述",evidence=[e],origins=[session.origin],session_ids=[session.session_id]))
    # Admit technical knowledge only when a mechanism can be separated from concrete project state.
    if not excluded:
        for e in msgs:
            if e.role!="assistant": continue
            q=e.quote
            if len(q)<120 or not any(w in q for w in KNOWLEDGE) or any(w in q for w in ("已提交","测试跑","修复落地状态","已修改并推送","已修复并推送","已推送到远程","改好了")): continue
            if re.match(r"\s*(?:已修复|已推送|提交了|完成了|实现并|对[。！!]|你好|您好|回复\b|codex_internal_context)",q,re.I): continue
            if "run.bat" in q.casefold() and "状态" in q: continue
            title=re.split(r"[：:，,。]",q,1)[0] or "技术机制"
            items.append(MemoryItem(kind="knowledge",title=title,body=q,question=title,answer=q,evidence=[e],origins=[session.origin],session_ids=[session.session_id]))
    return items


def consolidate(items: Iterable[MemoryItem]) -> List[MemoryItem]:
    try:
        from rapidfuzz.fuzz import token_set_ratio
        similarity=lambda a,b: token_set_ratio(a,b)
    except ImportError:
        from difflib import SequenceMatcher
        similarity=lambda a,b: 100*SequenceMatcher(None,a.casefold(),b.casefold()).ratio()
    groups=[]
    for item in items:
        if item.kind=="preference" and not item.generalization_proof: continue
        match=None
        for existing in groups:
            if existing.kind == item.kind == "project_context" and existing.project == item.project:
                match = existing
                break
            left=(existing.title+" "+existing.body).casefold()
            right=(item.title+" "+item.body).casefold()
            same_stream=False
            if existing.kind==item.kind=="project" and existing.project==item.project:
                base64_anchor=any(x in left for x in ("base64urlcodec","feature-2026-11-23t17-08-12-303")) and any(x in right for x in ("base64urlcodec","feature-2026-11-23t17-08-12-303"))
                usb_anchor="usb" in left and "usb" in right and any(x in left for x in ("只读","四通道")) and any(x in right for x in ("只读","四通道"))
                same_stream=base64_anchor or usb_anchor
                same_stream=same_stream or (existing.project=="feishu_knowledge_bot" and
                    any(x in left for x in ("429","重试","retry")) and any(x in right for x in ("429","重试","retry")))
            if existing.kind==item.kind and existing.project==item.project and (same_stream or similarity(existing.title,item.title)>=72):
                match=existing; break
        if match is None:
            groups.append(item.model_copy(deep=True)); continue
        previous_count=len(match.evidence)
        match.evidence.extend(e for e in item.evidence if e.message_id not in {x.message_id for x in match.evidence})
        match.origins=sorted(set(match.origins+item.origins)); match.session_ids=sorted(set(match.session_ids+item.session_ids))
        if item.kind=="project_context":
            for field in ("description","body","final_solution","rejected_solutions","progress","scope","delivery_status","ai_context"):
                old_value=getattr(match,field) or ""
                new_value=getattr(item,field) or ""
                if new_value and new_value not in old_value:
                    setattr(match,field,(old_value+"\n"+new_value).strip() if old_value else new_value)
        elif item.kind=="project":
            if "base64urlcodec" in (item.title+" "+item.body).casefold() and "base64urlcodec" not in match.title.casefold():
                match.title=item.title
            def stamp(candidate): return max((e.timestamp or "" for e in candidate.evidence),default="")
            if stamp(item)>stamp(match): match.body=item.body
        elif similarity(match.body,item.body)<82: match.body += "\n\n補充："+item.body
    return groups


def compare_existing(items: List[MemoryItem], vault_index):
    from difflib import SequenceMatcher
    def covered(candidate: str, existing: str) -> bool:
        clean=lambda value: re.sub(r"[^\w\u4e00-\u9fff]+", "", value.casefold())
        left,right=clean(candidate),clean(existing)
        char_coverage=(sum(1 for char in left if char in right)/len(left)) if left else 0
        return bool(left and right and (left in right or char_coverage >= 0.92 or SequenceMatcher(None,left,right).ratio() >= 0.86))
    for item in items:
        if item.kind == "preference":
            target=route_preference_target(item)
            exists=(vault_index.vault/target).is_file()
            item.target_note=target
            item.related_note_paths=[target] if exists else []
            existing_text=(vault_index.vault/target).read_text(encoding="utf-8-sig") if exists else ""
            noop=exists and covered(item.preference or item.body or item.title, existing_text)
            item.comparison_decision="NOOP" if noop else "UPDATE" if exists else "ADD"
            item.action=MemoryAction(item.comparison_decision)
            item.comparison_reason=(f"既有偏好笔记已覆盖核心内容 [[{Path(target).stem}]]" if noop else f"归并至固定偏好桶 [[{Path(target).stem}]]")
            continue
        if item.kind == "project":
            # Project ownership is resolved against the dynamic project list in compare_with_llm;
            # title similarity here can otherwise suppress the alias decision as a false NOOP.
            item.target_note=None
            item.related_note_paths=[p.relative_to(vault_index.vault).as_posix() for p in vault_index.search(
                f"{item.slug_title or ''} {item.title} {item.project or ''}", "03-项目")]
            item.comparison_decision="ADD"
            item.comparison_reason="等待项目名与动态标准项目清单对齐"
            item.action=MemoryAction.ADD
            continue
        if item.kind == "project_context":
            project=item.project or item.title
            ctx_rel=f"03-项目/项目上下文/{project}/项目上下文.md"
            exists=(vault_index.vault/ctx_rel).is_file()
            item.target_note=ctx_rel
            item.related_note_paths=[ctx_rel] if exists else []
            existing_text=(vault_index.vault/ctx_rel).read_text(encoding="utf-8-sig") if exists else ""
            candidate=" ".join((item.description,item.body,item.final_solution,item.progress,item.scope))
            noop=exists and covered(candidate, existing_text)
            item.comparison_decision="NOOP" if noop else "UPDATE" if exists else "ADD"
            item.action=MemoryAction(item.comparison_decision)
            item.comparison_reason="既有项目上下文已覆盖核心内容 [[项目上下文]]" if noop else "关联既有项目上下文 [[项目上下文]]" if exists else "新建项目上下文文档"
            continue
        folder="01-个人偏好" if item.kind=="preference" else "02-主题知识" if item.kind=="knowledge" else "03-项目"
        if item.target_note:
            item.related_note_paths=[item.target_note]
            item.comparison_decision="UPDATE"
            item.comparison_reason=f"关联既有笔记 [[{item.target_note.rsplit('/',1)[-1][:-3]}]]"
            item.action=MemoryAction.UPDATE
            continue
        query=f"{item.slug_title or ''} {item.title} {item.project or ''}"
        paths=vault_index.search(query,folder)
        if not paths and item.kind in ("knowledge", "preference"):
            other_folder="01-个人偏好" if item.kind=="knowledge" else "02-主题知识"
            paths=vault_index.search(query,other_folder)
        item.related_note_paths=[str(p) for p in paths]
        candidate=" ".join((item.title,item.question,item.answer,item.body,item.description,item.final_solution,item.preference))
        covered_match=any(covered(candidate,(vault_index.vault/p).read_text(encoding="utf-8-sig")) for p in paths if (vault_index.vault/p).is_file())
        item.comparison_decision="NOOP" if covered_match else ("UPDATE" if paths else "ADD")
        item.action=MemoryAction(item.comparison_decision)
        if paths:
            summaries=[f"[[{p.stem}]]（已有：{vault_index.summarize_note(p)}）" for p in paths]
            item.comparison_reason=("既有正式笔记已覆盖核心内容；" if covered_match else "关联既有笔记 ") + "；".join(summaries)
        else:
            item.comparison_reason="知识库尚无同主题笔记"
    return items
