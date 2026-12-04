"""Optional Pi CLI structured extractor; deterministic rules remain the offline fallback."""
import json
import hashlib
import re
import shutil
import subprocess
import tempfile
import sys
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional
from .extractor import _is_excluded
from .schemas import MemoryAction, MemoryItem, Session
from .extractor import PREFERENCE_BUCKETS, route_preference_target

SYSTEM_PROMPT = """你是会话知识提炼器。严格只输出符合此 JSON schema 的对象：
{"items":[{"kind":"project|knowledge|preference|project_context","title":"简短中文标题","slug_title":"简短中文标题","project":"项目名","evidence_ids":["..."],"generalization_proof":"跨任务长期适用的依据（仅 preference 必填）","delivery_status":"人读交付状态","description":"人读背景或定位","body":"核心架构（仅 project_context 使用）","final_solution":"最终方案或核心设计决策","rejected_solutions":"否决方案及原因","progress":"关键进展或核心预期","question":"一句话问题","answer":"人读简明解答","topic":"偏好主题","preference":"一句话可执行规则","scope":"适用场景或项目代码入口路径","ai_context":"供AI检索的完整技术细节（包含具体文件路径、函数/类名、错误码/HRESULT、Commit Hash、分支名、命令参数等，用分号或换行分隔）"}]}
7. 仅在全新项目首次确立整体定位与架构时才提炼 `kind="project_context"`；动态已知标准项目清单中已有项目（如 `个人知识沉淀`、`AI工作流引擎`、`DLP终端`、`feishu_knowledge_bot`）的日常迭代、Bug 修复、模板/索引改造与局部重构，一律提炼为 `kind="project"` 进入项目周报，绝不重复生成 `project_context`。
   若确需提炼 `project_context`，严格区分字段语义：`description` 只写整个项目的长期定位与初衷（禁止写单次故障或触发事件）；`body` 只写宏观模块架构与数据流（严禁出现文件名、函数名、变量名、测试命令等源码符号）；`final_solution` 写长期核心设计决策；`progress` 写长期核心预期（禁止写单次单测通过数或备份路径）；`scope` 填项目代码根目录。
kind="preference" 只能归并到以下 5 个固定文件，禁止新增第 6 个偏好文件：
01-个人偏好/编码与交付.md、01-个人偏好/测试与验证.md、01-个人偏好/沟通与分析.md、01-个人偏好/协作与文档偏好.md、01-个人偏好/学习方法.md。根据规则语义选择最匹配文件。
排版与提炼铁律：
1. 人读字段（description、body、final_solution、rejected_solutions、progress、delivery_status、question、answer、preference、scope）面向人工快速审核：必须极简、中文为主、严禁长串括号（）补充、严禁出现 Commit 哈希、严禁贴大段日志或逐分钟时间流水账、严禁输出“状态：待确认”、“模型置信度”、“不确定性”等描述。一句话能说清的绝不写两句；多步必须用 `1. xxx\\n2. xxx` 换行，最多不超过 4 条。
2. AI 读字段（ai_context）：把所有复杂技术锚点（涉及的源码文件名、函数名、宏名、错误码如 0x800703EE/C2059、Commit 哈希如 365570de、分支名、KCC 编号、具体注册表/路径）全部收进 `ai_context`，供后续 AI 检索。
3. 当 CWD 属于具体项目工作区（如 dlp-endpoint-v130-wt -> DLP终端）时，所有该项目的具体故障排查（包括 OpenLocalMachineGPO 0x800703EE、USB 只读通道拆分与回退、GPO 前后读取 pol 校验、Explorer 右键崩溃、C2059 编译绕过）必须输出 kind="project"、project="DLP终端"。
4. 当用户在具体项目会话中纠正 AI 的通用工作方式、排查纪律、工具使用约束或输出风格（如“必须先读日志再回答”“不要让我反复尝试”），即使没有“记住/以后都”等字眼，只要属于跨任务可复用的长期约束，也要单独拆出一条 kind="preference"，不要只归入 project。只接受有用户证据支持的明确长期规则，不要补造证据或结论。
5. 如果会话只是读取并转述 Obsidian 知识库中已有的偏好/规则笔记（例如直接引用 `01-个人偏好/` 中的既定规则），且没有新的增量结论或新规约，不要重复提炼为新的 kind="knowledge" 或 kind="preference" 候选。若用户针对 AI 回复连续反问/追问（如“啥意思？”“是有问题吗？”“能跑还是不能跑？”“要改吗？”“那你验啊”）以逼迫 AI 给明确结论或完整验证，必须结合紧邻上一条 ASSISTANT 回复，提炼关于 AI 回复明确性、判责定性或验证收尾的 kind="preference" 候选。
6. 主题知识（kind="knowledge"）只提炼可跨任务复用的技术机制、架构原理、根因级踩坑方案或已验证的操作指南；一次性状态询问、工具暂不支持/受阻等待排期的问答（如“功能暂不支持、等版本更新”）不要输出为 kind="knowledge"。
项目命名必须对齐动态已知项目清单：若对话涉及清单中的项目（包括英文仓库名、子目录名、简称或中英文别名），必须直接复用清单中的标准项目名，不得另起别名；仅当确实是全新项目或无法确定归属时才使用新名。"""
REDUCE_PROMPT = """归并同主题候选并输出符合相同 JSON schema 的对象：{"items":[...]}。
1. 同一 session 的 DLP终端 USB 只读与 OpenLocalMachineGPO/0x800703EE/GPO 排障必须合并为一份 kind="project"、project="DLP终端" 的完整项目进展。
2. 保持人读字段（description、final_solution、rejected_solutions、progress、delivery_status）极简、分行清晰、无括号堆砌、无 commit 哈希；将所有技术符号、文件路径、错误码、commit 哈希合并保留在 ai_context 中。
3. 保留并合理归并 kind="preference" 候选，避免误合并进 project。
4. 保留所有关键 evidence_ids。
5. `chatgpt_web_sync_v2` / `knowkeep` / `个人知识沉淀` 工作区里的功能开发、索引/模板改造、脚本优化和 Bug 修复都归并为 `kind="project"`、`project="个人知识沉淀"`；已有项目上下文的项目常规迭代不生成 `project_context`。相同项目的 `project_context` 必须合为至多一条。
6. 项目名必须复用下方动态已知项目清单的标准名称；英文仓库名、子目录名、简称及中英文别名均映射到标准名，不得另造项目名。只有确认为全新项目时才使用新名，归属不明时保留原名并标记待人工确认。"""

CACHE_DIR = Path(__file__).resolve().parent / "state" / ".cache"

def _hidden_subprocess_kwargs(existing_flags: int = 0) -> dict:
    """Keep CLI children out of view when this pipeline runs on Windows."""
    if os.name != "nt":
        return {"creationflags": existing_flags} if existing_flags else {}
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = subprocess.SW_HIDE
    return {
        "creationflags": existing_flags | subprocess.CREATE_NO_WINDOW,
        "startupinfo": startupinfo,
    }

def _cached(prompt: str, model: str, system_prompt: str, loader, no_cache: bool):
    key = hashlib.sha256((model + "\\0" + system_prompt + "\\0" + prompt).encode("utf-8")).hexdigest()
    path = CACHE_DIR / f"{key}.json"
    if not no_cache:
        try:
            raw=json.loads(path.read_text(encoding="utf-8"))
            return [MemoryItem.model_validate(x) for x in raw]
        except (OSError, ValueError, TypeError):
            pass
    result=loader()
    if result is not None:
        CACHE_DIR.mkdir(parents=True,exist_ok=True)
        path.write_text(json.dumps([x.model_dump(mode="json") for x in result],ensure_ascii=False,indent=2),encoding="utf-8")
    return result

def pi_available() -> bool:
    return shutil.which("pi") is not None

def codex_available() -> bool:
    return shutil.which("codex") is not None

def _write_clean_transcript(session: Session, prefix_count: int = 0) -> Path:
    path=CACHE_DIR.parent/".transcripts"/f"{session.origin}_{session.session_id}.md"
    path.parent.mkdir(parents=True,exist_ok=True)
    ordered=sorted(enumerate(session.messages),key=lambda pair:(pair[1].timestamp or "",pair[0]))
    lines=[]
    dialogue=[]
    for _,e in ordered:
        if e.role in ("user","assistant"):
            dialogue.append(f"[{e.message_id}] {e.timestamp or ''} {e.role.upper()}: {e.quote[:2000]}")
    if prefix_count > 0:
        lines.append("## 历史前情（仅作上下文参考，严禁对本区重复提炼）")
        lines.extend(dialogue[:prefix_count])
        lines.append("\n---\n")
        lines.append("## 新增待提炼对话（请仅针对本区内容提炼候选）")
        lines.extend(dialogue[prefix_count:])
    else:
        lines=dialogue
    path.write_text("\n\n".join(lines)+("\n" if lines else ""),encoding="utf-8")
    return path

def _known_projects_text(known_projects: Optional[List[str]]) -> str:
    names = sorted(set(known_projects or []), key=lambda value: (value.casefold(), value))
    return "动态已知标准项目清单：" + ("、".join(names) if names else "（暂无）")


def _build_session_prompt(session: Session, transcript_path: Optional[Path] = None, prefix_count: int = 0,
                          known_projects: Optional[List[str]] = None) -> str:
    transcript_path=transcript_path or _write_clean_transcript(session,prefix_count=prefix_count)
    content=transcript_path.read_text(encoding="utf-8")
    digest=hashlib.sha256(content.encode("utf-8")).hexdigest()
    return (f"SESSION_ID={session.session_id}\nORIGIN={session.origin}\nCWD={session.cwd}\nTITLE={session.title}\n"
            f"TRANSCRIPT_FILE={transcript_path.resolve()}\nTRANSCRIPT_CHARS={len(content)}\nTRANSCRIPT_LINES={len(content.splitlines())}\nTRANSCRIPT_SHA256={digest}\n"
            "请使用文件读取/搜索工具自行通读或分段检索该对话文件，完整核对用户消息与紧邻的助手回复上下文，再严格按 JSON schema 输出提炼结果。\n"
            + ("本次仅传入增量切片，请仅针对“新增待提炼对话”部分提炼候选，“历史前情”只用于理解反问/指代上下文。\n" if prefix_count > 0 else "")
            + _known_projects_text(known_projects) + "\n"
            + "每条候选请列出 evidence_ids。没有可信候选就返回 {\"items\":[]}。")

def extraction_cache_hit(session: Session, model: str, prefix_count: int = 0, known_projects: Optional[List[str]] = None) -> bool:
    prompt=_build_session_prompt(session,prefix_count=prefix_count,known_projects=known_projects)
    return _cache_exists(prompt,model,SYSTEM_PROMPT)

def _cache_exists(prompt: str, model: str, system_prompt: str) -> bool:
    key=hashlib.sha256((model+"\\0"+system_prompt+"\\0"+prompt).encode("utf-8")).hexdigest()
    return (CACHE_DIR/f"{key}.json").is_file()

def reduction_cache_hit(items: List[MemoryItem], model: str, known_projects: Optional[List[str]] = None) -> bool:
    aggregate=json.dumps({"items":[x.model_dump(mode="json") for x in items], "known_projects":sorted(set(known_projects or []))},ensure_ascii=False,sort_keys=True)
    prompt=REDUCE_PROMPT+"\n"+_known_projects_text(known_projects)
    return _cache_exists(aggregate,model,prompt)

def _call_pi(prompt: str, model: str, timeout: int = 180, system_prompt: str = SYSTEM_PROMPT, no_tools: bool = False) -> str:
    pi_cmd=shutil.which("pi")
    if not pi_cmd: raise RuntimeError("pi CLI is unavailable")
    ps1=Path(pi_cmd).with_suffix(".ps1")
    if not ps1.exists(): raise RuntimeError("pi PowerShell launcher not found")
    temp_path=None
    try:
        with tempfile.NamedTemporaryFile("w",encoding="utf-8",suffix=".md",delete=False) as f:
            f.write(system_prompt+"\n\n"+prompt); temp_path=Path(f.name)
        cmd=["powershell.exe","-NoProfile","-ExecutionPolicy","Bypass","-File",str(ps1)]
        if no_tools: cmd.append("--no-tools")
        else: cmd.extend(["--tools","read,grep,find,ls"])
        cmd.extend(["--no-context-files","--no-extensions","--no-mcp","--no-session","--model",model,"--print","--",f"@{temp_path}"])
        result=subprocess.run(cmd,stdin=subprocess.DEVNULL,capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=timeout,**_hidden_subprocess_kwargs())
        if result.returncode: raise RuntimeError(result.stderr[-1200:] or f"pi exited {result.returncode}")
        return result.stdout
    finally:
        if temp_path and temp_path.exists(): temp_path.unlink()

_CODEX_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["project", "knowledge", "preference", "project_context"]},
                    "title": {"type": "string"},
                    "slug_title": {"type": ["string", "null"]},
                    "project": {"type": ["string", "null"]},
                    "evidence_ids": {"type": "array", "items": {"type": "string"}},
                    "generalization_proof": {"type": ["string", "null"]},
                    "delivery_status": {"type": ["string", "null"]},
                    "description": {"type": ["string", "null"]},
                    "body": {"type": ["string", "null"]},
                    "final_solution": {"type": ["string", "null"]},
                    "rejected_solutions": {"type": ["string", "null"]},
                    "progress": {"type": ["string", "null"]},
                    "question": {"type": ["string", "null"]},
                    "answer": {"type": ["string", "null"]},
                    "topic": {"type": ["string", "null"]},
                    "preference": {"type": ["string", "null"]},
                    "scope": {"type": ["string", "null"]},
                    "ai_context": {"type": ["string", "null"]},
                },
                "required": [
                    "kind", "title", "slug_title", "project", "evidence_ids",
                    "generalization_proof", "delivery_status", "description", "body",
                    "final_solution", "rejected_solutions", "progress",
                    "question", "answer", "topic", "preference", "scope", "ai_context",
                ],
                "additionalProperties": False,
            },
        }
    },
    "required": ["items"],
    "additionalProperties": False,
}

def _call_codex(prompt: str, timeout: int = 180, system_prompt: str = SYSTEM_PROMPT, output_schema: Optional[dict] = _CODEX_OUTPUT_SCHEMA) -> str:
    codex_cmd=shutil.which("codex")
    if not codex_cmd: raise RuntimeError("codex CLI is unavailable")
    out_path=None; schema_path=None
    try:
        with tempfile.NamedTemporaryFile("w",encoding="utf-8",suffix=".txt",delete=False) as f:
            out_path=Path(f.name)
        if output_schema is not None:
            with tempfile.NamedTemporaryFile("w",encoding="utf-8",suffix=".json",delete=False) as sf:
                json.dump(output_schema,sf,ensure_ascii=False); schema_path=Path(sf.name)
        transcript_dir=str((CACHE_DIR.parent/".transcripts").resolve())
        cmd=[codex_cmd,"exec","--ephemeral","--skip-git-repo-check","-s","read-only","-c","mcp_servers={}","--add-dir",transcript_dir]
        if schema_path: cmd.extend(["--output-schema",str(schema_path)])
        cmd.extend(["-o",str(out_path),"-"])
        result=subprocess.run(cmd,input=system_prompt+"\n\n"+prompt,capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=timeout,**_hidden_subprocess_kwargs())
        content=out_path.read_text(encoding="utf-8") if out_path.exists() else ""
        if result.returncode != 0 and not content.strip():
            raise RuntimeError(result.stderr[-1200:] or f"codex exited {result.returncode}")
        return content
    finally:
        if out_path and out_path.exists(): out_path.unlink()
        if schema_path and schema_path.exists(): schema_path.unlink()

def _decode_json(text: str):
    try: return json.loads(text)
    except ValueError:
        start=text.find("{"); end=text.rfind("}")
        if start<0 or end<start: raise
        return json.loads(text[start:end+1])

def _call_model_json(prompt: str, model: str, timeout: int = 240, system_prompt: str = SYSTEM_PROMPT, output_schema: Optional[dict] = _CODEX_OUTPUT_SCHEMA) -> tuple[dict, str]:
    last_error=None
    if pi_available():
        try:
            return _decode_json(_call_pi(prompt,model,timeout=timeout,system_prompt=system_prompt)),"pi"
        except Exception as exc:
            last_error=exc
            print(f"[knowkeep-oss] pi 调用失败，尝试 codex：{exc}",file=sys.stderr,flush=True)
    if codex_available():
        try:
            return _decode_json(_call_codex(prompt,timeout=max(timeout,120),system_prompt=system_prompt,output_schema=output_schema)),"codex"
        except Exception as exc:
            last_error=exc
            print(f"[knowkeep-oss] codex 调用失败：{exc}",file=sys.stderr,flush=True)
    if last_error is not None: raise last_error
    raise RuntimeError("pi and codex CLIs are unavailable")


COMPARE_PROMPT = """你是 Obsidian 知识库候选查重审核器。只输出 JSON：{"items":[{"idx":0,"action":"NOOP|UPDATE|ADD","target_note":"相对路径或空字符串","reason":"一句中文原因","aligned_project":"标准项目名或空字符串","project_uncertain":false,"candidate_projects":[]}]}。
逐一判断所有候选：NOOP 表示已有内容同义或完整覆盖；UPDATE 表示应补充合并到已有主题笔记；ADD 表示全新条目。候选正文摘要和 INDEX.md 命中的正式笔记节选共同构成判断依据。如果既有正式笔记已覆盖候选核心内容、没有实质增量，必须判定为 NOOP。UPDATE 的 target_note 必须是 INDEX.md 列出的真实相对路径。
kind="project" 必须结合动态已知项目清单和 INDEX.md 判断归属：若候选是清单中项目的英文仓库名、子目录名、简称或中英文别名，在 aligned_project 返回标准名；若无法判断候选是全新项目还是已有项目别名，设 project_uncertain=true 并列出疑似候选项目及原因。明确全新项目时 project_uncertain=false。
kind="preference" 必须且只能路由到以下五个固定文件之一："""+"、""".join(PREFERENCE_BUCKETS)+"""。绝不新增第六个偏好文件；即使候选返回 ADD 或其他文件名，系统仍会强制纠偏至最匹配固定桶，目标已存在时使用 UPDATE。"""
COMPARE_SCHEMA = {"type":"object","properties":{"items":{"type":"array","items":{"type":"object","properties":{"idx":{"type":"integer"},"action":{"type":"string","enum":["NOOP","UPDATE","ADD"]},"target_note":{"type":"string"},"reason":{"type":"string"},"aligned_project":{"type":"string"},"project_uncertain":{"type":"boolean"},"candidate_projects":{"type":"array","items":{"type":"string"}}},"required":["idx","action","target_note","reason","aligned_project","project_uncertain","candidate_projects"],"additionalProperties":False}}},"required":["items"],"additionalProperties":False}


def compare_with_llm(items: List[MemoryItem], vault: Path, model: str = "csbu/glm-5.3-flash", no_cache: bool = False,
                     known_projects: Optional[List[str]] = None) -> Optional[List[MemoryItem]]:
    vault=Path(vault)
    if known_projects is None:
        from .vault_store import list_known_projects
        known_projects=list_known_projects(vault)
    if not items:
        return None
    result=[item.model_copy(deep=True) for item in items]
    for item in result:
        if item.kind == "preference":
            if getattr(item.action,"value",item.action)=="NOOP":
                continue
            target=route_preference_target(item)
            exists=(vault/target).is_file()
            item.target_note=target
            item.action=MemoryAction.UPDATE if exists else MemoryAction.ADD
            item.comparison_decision=item.action.value
            item.related_note_paths=[target] if exists else []
            item.comparison_reason=f"归并至固定偏好桶 [[{Path(target).stem}]]"
            continue
        if item.kind == "project_context":
            if getattr(item.action,"value",item.action)=="NOOP":
                continue
            project=item.project or item.title
            ctx_rel=f"03-项目/项目上下文/{project}/项目上下文.md"
            item.action=MemoryAction.UPDATE if (vault/ctx_rel).is_file() else MemoryAction.ADD
            item.comparison_decision=item.action.value
            item.target_note=ctx_rel
            item.related_note_paths=[ctx_rel] if item.action==MemoryAction.UPDATE else []
            item.comparison_reason="关联既有项目上下文 [[项目上下文]]" if item.action==MemoryAction.UPDATE else "新建项目上下文文档"
    candidates=[(i,item) for i,item in enumerate(result)
                if item.kind in ("preference","knowledge","project_context","project")
                and getattr(item.action,"value",item.action)!="NOOP"]
    if not candidates or (not pi_available() and not codex_available()) or not (vault/"INDEX.md").is_file():
        _mark_fuzzy_unknown_projects(result, known_projects)
        return result
    try:
        index_text=(vault/"INDEX.md").read_text(encoding="utf-8")
        listed=[]
        for folder in ("01-个人偏好","02-主题知识","03-项目"):
            root=vault/folder
            if root.is_dir(): listed.extend(p.relative_to(vault).as_posix() for p in sorted(root.rglob("*.md")))
        rows=[]
        for idx,item in candidates:
            rows.append({"idx":idx,"kind":item.kind,"title":item.title,"project":item.project,"known_projects":known_projects,"topic":item.topic or item.question,
                         "question":item.question,"preference":item.preference,"answer":item.answer,"scope":item.scope,
                         "description":item.description,"body":item.body,"final_solution":item.final_solution,"progress":item.progress})
        relevant_paths=set()
        for _,item in candidates:
            for path in item.related_note_paths:
                resolved=Path(path)
                if resolved.is_absolute():
                    try: path=resolved.resolve().relative_to(vault.resolve()).as_posix()
                    except ValueError: continue
                relevant_paths.add(str(path).replace("\\","/"))
        for idx,item in candidates:
            if item.kind=="project_context":
                relative=f"03-项目/项目上下文/{item.project or item.title}/项目上下文.md"
                if (vault/relative).is_file(): relevant_paths.add(relative)
        excerpt_paths=[path for path in sorted(relevant_paths) if path in listed]
        excerpts=[]
        for relative in excerpt_paths[:12]:
            try:
                note_text=(vault/relative).read_text(encoding="utf-8-sig")
            except (OSError,UnicodeError):
                continue
            excerpts.append(f"\n### {relative}\n{note_text[:1800]}")
        prompt=(f"INDEX.md 原文：\n{index_text}\n\n01/02/03 目录中的文件路径：\n"+
                "\n".join(listed)+"\n\n正式笔记正文摘要/节选：\n"+"".join(excerpts)+"\n\n候选列表：\n"+json.dumps(rows,ensure_ascii=False))
        data,_=_call_model_json(prompt,model,system_prompt=COMPARE_PROMPT,output_schema=COMPARE_SCHEMA)
        by_idx={}
        for raw in data.get("items",[]):
            try: by_idx[int(raw["idx"])]=raw
            except (KeyError,TypeError,ValueError): continue
        for idx,item in candidates:
            raw=by_idx.get(idx)
            if not raw: continue
            if item.kind == "project":
                aligned=str(raw.get("aligned_project") or "").strip()
                uncertain=bool(raw.get("project_uncertain", False))
                suggestions=[str(value).strip() for value in raw.get("candidate_projects",[]) if str(value).strip()]
                if item.project in known_projects:
                    aligned=item.project
                    item.needs_project_review=False
                    item.candidate_projects=[]
                    item.related_note_paths=[f"03-项目/{aligned}"]
                    item.comparison_reason=str(raw.get("reason") or f"项目名已匹配标准项目 {aligned}")
                elif aligned in known_projects:
                    item.project=aligned
                    item.needs_project_review=False
                    item.candidate_projects=[]
                    item.related_note_paths=[f"03-项目/{aligned}"]
                    item.comparison_reason=str(raw.get("reason") or f"项目别名已对齐到标准项目 {aligned}")
                elif uncertain:
                    item.needs_project_review=True
                    item.candidate_projects=suggestions
                    item.related_note_paths=[f"03-项目/{name}" for name in suggestions if name in known_projects]
                    candidates_text="、".join(suggestions) or "未能确定"
                    item.comparison_decision="REVIEW"
                    item.comparison_reason=str(raw.get("reason") or f"项目 {item.project or item.title} 可能是既有项目别名；疑似：{candidates_text}")
                else:
                    item.needs_project_review=False
                    item.candidate_projects=[]
                    item.comparison_reason=str(raw.get("reason") or "模型判断为全新项目")
                if not uncertain and raw.get("action") == "NOOP":
                    item.action=MemoryAction.NOOP
                    item.comparison_decision="NOOP"
                    item.comparison_reason=str(raw.get("reason") or "已有项目周报已覆盖本条内容")
                continue
            action=raw.get("action")
            if action not in ("NOOP","UPDATE","ADD"): continue
            target=str(raw.get("target_note") or "").strip().replace("\\","/")
            if action=="UPDATE":
                p=Path(target)
                resolved=(vault/target).resolve() if target else None
                if p.is_absolute() or ".." in p.parts or not target or target not in listed or not resolved.is_relative_to(vault.resolve()) or not resolved.is_file():
                    target=""
                    action="ADD"
            else: target=""
            item=result[idx]
            if item.kind == "preference":
                # A model suggestion can never create or redirect a preference file.
                target=route_preference_target(item)
                exists=(vault/target).is_file()
                action="NOOP" if raw.get("action")=="NOOP" else "UPDATE" if exists else "ADD"
                item.target_note=target
                item.action=action; item.comparison_decision=action
                item.related_note_paths=[target] if exists else []
                item.comparison_reason=str(raw.get("reason") or f"归并至固定偏好桶 [[{Path(target).stem}]]")
                continue
            item.action=action; item.comparison_decision=action; item.target_note=target or None
            item.related_note_paths=[target] if target else []
            item.comparison_reason=str(raw.get("reason") or "AI 完成知识库查重")
        return result
    except Exception as exc:
        print(f"[knowkeep-oss] AI 查重失败，改用离线查重：{exc}",file=sys.stderr,flush=True)
        _mark_fuzzy_unknown_projects(result, known_projects)
        return None


def _mark_fuzzy_unknown_projects(items: List[MemoryItem], known_projects: List[str]) -> None:
    from difflib import SequenceMatcher
    normalize=lambda value: re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", (value or "").casefold())
    known=[(name,normalize(name)) for name in known_projects]
    for item in items:
        if item.kind != "project" or not item.project or item.project in known_projects:
            continue
        candidate=normalize(item.project)
        matches=[name for name,norm in known if candidate and norm and
                 (candidate in norm or norm in candidate or SequenceMatcher(None,candidate,norm).ratio() >= 0.65)]
        if matches:
            item.needs_project_review=True
            item.candidate_projects=matches
            item.related_note_paths=[f"03-项目/{name}" for name in matches]
            item.comparison_decision="REVIEW"
            item.comparison_reason=f"离线模式无法判断项目名 {item.project} 是否为既有项目别名；疑似：{'、'.join(matches)}"


MERGE_PROMPT = """请把候选正文融入目标笔记。完整保留既有标题、章节结构和全部有效内容，严禁删掉已有条目；把新知识合入最合适的章节，必要时按原格式加小节，并合并去重相似表述。把新技术锚点和来源合并到文末唯一的 `## AI 检索与来源（人审可略过）`（仅保留“主题 + 来源/技术锚点/用户原话”，不要把偏好、适用条件等正文重复写进 AI 检索区）。若目标路径属于 `03-项目/项目上下文/`，必须严格保持 `# <项目名> - 项目上下文` 或 `# <项目名> - 否决项` 对应模板章节结构；项目上下文只保留否决项文件的指向，不得把 `## 已否决方案` 或 `## 已否决方案（将同步至否决项.md）` 重复章节留在 `项目上下文.md`。只输出完整 Markdown，不要代码围栏。"""

def merge_note_with_llm(existing_text: str, candidate_text: str, target_rel: str, model: str = "csbu/glm-5.3-flash") -> Optional[str]:
    if not pi_available() and not codex_available(): return None
    prompt=f"目标文件：{target_rel}\n\n既有笔记全文：\n{existing_text}\n\n待合并候选正文：\n{candidate_text}"
    text=""
    def valid_markdown(value):
        value=re.sub(r"^\s*```(?:markdown|md)?\s*|\s*```\s*$","",(value or "").strip(),flags=re.I)
        return value.rstrip()+"\n" if value and re.search(r"(?m)^# ",value) else None
    if pi_available():
        try: text=_call_pi(prompt,model,system_prompt=MERGE_PROMPT,no_tools=True)
        except Exception as exc: print(f"[knowkeep-oss] pi 智能合并失败，尝试 codex：{exc}",file=sys.stderr,flush=True)
    result=valid_markdown(text)
    if result is None and codex_available():
        try: result=valid_markdown(_call_codex(prompt,system_prompt=MERGE_PROMPT,output_schema=None))
        except Exception as exc: print(f"[knowkeep-oss] codex 智能合并失败：{exc}",file=sys.stderr,flush=True)
    return result

def extract_with_pi(session: Session, model: str = "csbu/glm-5.3-flash", no_cache: bool = False, prefix_count: int = 0,
                    known_projects: Optional[List[str]] = None) -> Optional[List[MemoryItem]]:
    if not pi_available() and not codex_available(): return None
    prompt=_build_session_prompt(session,prefix_count=prefix_count,known_projects=known_projects)
    def compute():
      data,engine=_call_model_json(prompt,model)
      if engine=="codex": print("[knowkeep-oss] pi 不可用，已切换 codex 兜底",file=sys.stderr,flush=True)
      return _parse_extraction(data,session)
    return _cached(prompt,model,SYSTEM_PROMPT,compute,no_cache)

def _parse_extraction(data, session):
    by_id={e.message_id:e for e in session.messages}
    excluded=_is_excluded(session)
    result=[]
    for raw in data.get("items",[]):
        try:
            raw=dict(raw); ids=raw.pop("evidence_ids",[])
            evidence=[by_id[x] for x in ids if x in by_id]
            kind=raw.get("kind")
            fault_text=(str(raw.get("title", ""))+" "+str(raw.get("body", ""))+" "+" ".join(e.quote for e in evidence)).casefold()
            personal_workspace=any(w in session.cwd.casefold() for w in ("chatgpt_web_sync_v2", "knowkeep"))
            project_activity=any(x in fault_text for x in ("功能开发","脚本改造","bug 修复","bug修复","模板优化","改造","修复","周报按项目拆分","硬模板控制"))
            if personal_workspace and project_activity and kind != "preference":
                raw.update(kind="project",project="个人知识沉淀")
                kind="project"
            project_workspace=any(x in session.cwd.casefold() for x in ("dlp-endpoint", "rjepagent", "rjepmonitor"))
            concrete_fault=any(x in fault_text for x in ("openlocalmachinegpo", "0x800703ee", "rjepagent", "usb只读", "usb 只读"))
            if kind not in ("preference", "project_context") and project_workspace and concrete_fault:
                raw.update(kind="project", project="DLP终端")
                raw.setdefault("description", "DLP终端工作区中排查 USB 只读策略失效及 OpenLocalMachineGPO 故障。")
                raw.setdefault("final_solution", "最终处理方案以会话证据中用户确认或实际实施的方案为准。")
                raw.setdefault("rejected_solutions", "未见明确否决方案记录。")
                raw.setdefault("progress", "排查时间线与验证结论以所引用户、Assistant 和工具证据分别归纳。")
                raw.setdefault("proposed_at", next((e.timestamp for e in evidence if e.timestamp), ""))
                raw.setdefault("progress_at", next((e.timestamp for e in reversed(evidence) if e.timestamp), ""))
                raw.setdefault("slug_title", "USB只读与OpenLocalMachineGPO故障排查")
                kind="project"
            if not evidence: continue
            if kind=="preference":
                user_quotes="\n".join(e.quote for e in evidence if e.role=="user")
                if not any(e.role == "user" for e in evidence): continue
                if not raw.get("generalization_proof"):
                    raw["generalization_proof"] = "由用户明确提出的通用协作/执行约束支持"
            raw.update(evidence=evidence,origins=[session.origin],session_ids=[session.session_id])
            for k in ("slug_title","delivery_status","description","final_solution","rejected_solutions","progress","question","answer","topic","preference","scope","ai_context"):
                if raw.get(k) is None: raw.pop(k,None)
            item=MemoryItem(**raw)
            if excluded and item.kind not in ("preference", "project_context"): continue
            if item.kind=="knowledge" and any(x in item.title+item.body for x in ("已提交","测试通过","修复状态")): continue
            result.append(item)
        except Exception:
            continue
    return result

def reduce_with_pi(items: List[MemoryItem], model: str = "csbu/glm-5.3-flash", no_cache: bool = False,
                   known_projects: Optional[List[str]] = None) -> Optional[List[MemoryItem]]:
    aggregate=json.dumps({"items":[x.model_dump(mode="json") for x in items], "known_projects":sorted(set(known_projects or []))},ensure_ascii=False,sort_keys=True)
    prompt=REDUCE_PROMPT+"\n"+_known_projects_text(known_projects)
    return _cached(aggregate,model,prompt,lambda: _reduce_uncached(items,model,known_projects),no_cache)

def _reduce_uncached(items: List[MemoryItem], model: str, known_projects: Optional[List[str]] = None) -> Optional[List[MemoryItem]]:
    if not items or (not pi_available() and not codex_available()): return None
    try:
        from rapidfuzz.fuzz import token_set_ratio
        similarity=lambda a,b: token_set_ratio(a,b)
    except ImportError:
        from difflib import SequenceMatcher
        similarity=lambda a,b: 100*SequenceMatcher(None,a.casefold(),b.casefold()).ratio()
    clusters=[]
    for item in items:
        target=(item.title+" "+item.body).casefold()
        matched=None
        for cluster in clusters:
            for other in cluster:
                candidate=(other.title+" "+other.body).casefold()
                same_retry=item.project==other.project=="feishu_knowledge_bot" and any(x in target for x in ("429","retry","重试")) and any(x in candidate for x in ("429","retry","重试"))
                same_usb=item.kind==other.kind=="project" and "usb" in target and "usb" in candidate and any(x in target for x in ("只读","四通道")) and any(x in candidate for x in ("只读","四通道"))
                same_base64=any(x in target for x in ("base64urlcodec","feature-2026-11-23t17-08-12-303")) and any(x in candidate for x in ("base64urlcodec","feature-2026-11-23t17-08-12-303"))
                if item.kind==other.kind and item.project==other.project and (same_retry or same_usb or same_base64 or similarity(item.title,other.title)>=78):
                    matched=cluster; break
            if matched is not None: break
        if matched is None: clusters.append([item])
        else: matched.append(item)
    reduced=[]
    for cluster in clusters:
        if len(cluster)<2:
            reduced.extend(cluster); continue
        refs={}; owners={}; rows=[]
        for i,item in enumerate(cluster):
            evidence_ids=[]
            for j,e in enumerate(item.evidence):
                ref=f"e{i}_{j}"; refs[ref]=e; owners[ref]=item; evidence_ids.append(ref)
            rows.append({"kind":item.kind,"title":item.title,"slug_title":item.slug_title,"body":item.body,"project":item.project,
                         **{k:getattr(item,k) for k in ("description","final_solution","rejected_solutions","progress","delivery_status","ai_context","question","answer","topic","preference","scope","uncertainty","proposed_at","decided_at","progress_at")},
                         "generalization_proof":item.generalization_proof,"origins":item.origins,
                         "session_ids":item.session_ids,"evidence_ids":evidence_ids})
        try:
            prompt=json.dumps({"items":rows},ensure_ascii=False)+"\n"+_known_projects_text(known_projects)
            data,_engine=_call_model_json(prompt,model,system_prompt=REDUCE_PROMPT+"\n"+_known_projects_text(known_projects))
            added=0
            for raw in data.get("items",[]):
                try:
                    raw=dict(raw); ids=raw.pop("evidence_ids",[])
                    evidence=[refs[x] for x in ids if x in refs]
                    if not evidence: continue
                    source_items=list({id(owners[x]):owners[x] for x in ids if x in owners}.values())
                    raw.update(evidence=evidence,
                               origins=sorted({o for item in source_items for o in item.origins}),
                               session_ids=sorted({sid for item in source_items for sid in item.session_ids}))
                    reduced.append(MemoryItem(**raw)); added+=1
                except Exception:
                    continue
            if not added: reduced.extend(cluster)
        except Exception:
            reduced.extend(cluster)
    return reduced or None
