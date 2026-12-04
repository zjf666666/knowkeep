import re
import hashlib
from datetime import date
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional


SCAFFOLD = re.compile(r"<!--\s*knowledge-merge:.*?-->.*?$|已有内容对比：.*?$|文件字节(?:偏移|范围).*?$|相关笔记：.*?$", re.I | re.M | re.S)


def list_known_projects(vault: Path) -> List[str]:
    """Return project names already represented by non-empty project directories."""
    root = Path(vault) / "03-项目"
    if not root.is_dir():
        return []
    names = set()
    context_root = root / "项目上下文"
    if context_root.is_dir():
        names.update(p.name for p in context_root.iterdir() if p.is_dir())
    for path in root.iterdir():
        if path.name == "项目上下文" or not path.is_dir():
            continue
        try:
            if next(path.iterdir(), None) is not None:
                names.add(path.name)
        except OSError:
            continue
    return sorted(names, key=lambda value: (value.casefold(), value))


def _evidence_quote(text: str) -> str:
    """Return one complete human sentence, never raw tool output or a clipped quote."""
    value=re.sub(r"\s+", " ", text).strip()
    if not value or re.search(r"\b(?:FullName\s+Length|Script completed|toolResult)\b",value,re.I):
        return ""
    # The source section is an index, not a transcript. Keep a whole sentence only.
    match=re.search(r"^(.{1,500}?[。！？!?])(?:\s|$)",value)
    return match.group(1) if match else ""


def _beijing(timestamp: str) -> str:
    if not timestamp or timestamp == "时间未知": return "时间未知"
    try:
        value=datetime.fromisoformat(timestamp.replace("Z","+00:00"))
        if value.tzinfo is None: value=value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
    except (ValueError, TypeError): return timestamp


def _source(item) -> str:
    ids=[]
    for e in item.evidence:
        if e.role != "tool" and e.message_id not in ids: ids.append(e.message_id)
    times=sorted(_beijing(e.timestamp) for e in item.evidence if e.timestamp)
    period=f"{times[0]} 至 {times[-1]}" if times else item.evidence_period
    origins=" / ".join(item.origins) or "来源未标明"
    if not ids:
        ids=list(dict.fromkeys(e.message_id for e in item.evidence if e.message_id))
    ids_text="、".join(ids) if ids else "证据 ID 未提供"
    return f"{origins} 会话 {', '.join(item.session_ids) or 'ID 未知'}，北京时间范围为 {period}；关键消息 ID 为 {ids_text}。"


def _evidence_period(item) -> str:
    times=sorted(_beijing(e.timestamp) for e in item.evidence if e.timestamp)
    return f"{times[0]} 至 {times[-1]}" if times else item.evidence_period


class VaultIndex:
    def __init__(self, vault: Path):
        self.vault = Path(vault)
        self.notes=[]
        for p in self.vault.rglob("*.md") if self.vault.exists() else []:
            if p.name == "INDEX.md" or "10-待审核" in str(p) or "07-待整理" in str(p) or "99-归档" in str(p):
                continue
            try: self.notes.append((p, p.read_text(encoding="utf-8")))
            except (OSError,UnicodeError): pass

    def summarize_note(self, path: Path) -> str:
        for p, t in self.notes:
            if p == path:
                headings = [m.group(1).strip() for m in re.finditer(r"^#{2,3}\s+(.+)$", t, re.M)]
                headings = [h for h in headings if not any(k in h for k in ("问题描述", "问题方案", "最终方案", "否决方案", "问题进展", "AI 检索", "来源", "说明", "问题", "解答"))]
                if headings:
                    return "、".join(headings[:3])
                _, body, _ = parse_markdown(t)
                first_line = next((line.strip(" >-*#") for line in body.splitlines() if line.strip() and not line.strip().startswith(("#", ">", "<!--"))), "")
                return first_line[:60] or path.stem
        return path.stem

    def search(self, query: str, folder: str = "") -> List[Path]:
        notes=[(p,t) for p,t in self.notes if not folder or folder in str(p)]
        stop={"问题","方案","进展","终端","项目","实现","修复","定位","机制","验证","测试","文件","代码","配置","windows","codex","pi","dlp","cli","安装","升级","接入","本机","工具","环境"}
        tokens=[w for w in re.findall(r"[a-z0-9_]{2,}|[\u4e00-\u9fff]{2,}",query.casefold()) if w not in stop]
        if not tokens:
            tokens=re.findall(r"\w+",query.casefold())
        ranked=[]
        for p,t in notes:
            stem_low=p.stem.casefold()
            text_low=t.casefold()
            stem_hits=sum(2 for tok in tokens if tok in stem_low)
            body_hits=sum(1 for tok in tokens if tok in text_low)
            score=stem_hits+body_hits
            # Require either a title match or at least 2 distinct specific keyword hits
            if stem_hits>=2 or body_hits>=2:
                ranked.append((score,p))
        ranked.sort(key=lambda x:x[0],reverse=True)
        return [p for _,p in ranked[:2]]


def _extract_trigger_condition(path: Path, text: str) -> str:
    """Extract a human-readable trigger condition from preference notes."""
    triggers = []
    for m in re.finditer(r"^-\s*\*?\*?(?:适用|范围)\*?\*?[：:]\s*(.+)$", text, re.M):
        val = m.group(1).strip().rstrip("。；;")
        if "触发条件为" in val:
            cond = val.split("触发条件为", 1)[1].strip()
        elif "；" in val:
            cond = val.split("；", 1)[1].strip()
        else:
            cond = val
        cond = re.sub(r"^(?:所有|针对|涉及)", "", cond).strip("。；; ")
        if cond and cond not in triggers and cond != "通用":
            triggers.append(cond)
    if triggers:
        joined = " / ".join(triggers[:3])
        return joined[:85] + ("…" if len(joined) > 85 else "")
    return f"涉及{path.stem}相关任务时"


def _render_project_index(vault: Path) -> List[str]:
    """Build a compact per-project index keyed by configured Git repo names."""
    from .config import PROJECT_GIT_REPOS

    project_root = vault / "03-项目"
    if not project_root.is_dir():
        return ["- （暂无项目）"]

    known = list_known_projects(vault)
    context_aliases = {
        str(cfg.get("context")): name
        for name, cfg in PROJECT_GIT_REPOS.items()
        if isinstance(cfg, dict) and cfg.get("context")
    }
    ordered_names = []
    for name in [*PROJECT_GIT_REPOS.keys(), *known]:
        canonical = context_aliases.get(name, name)
        if canonical not in ordered_names:
            ordered_names.append(canonical)

    lines = []
    for name in ordered_names:
        cfg = PROJECT_GIT_REPOS.get(name) or {}
        repos = cfg.get("repos") if isinstance(cfg, dict) else None
        ctx_name = cfg.get("context", name) if isinstance(cfg, dict) else name
        ctx_rel = f"03-项目/项目上下文/{ctx_name}/项目上下文.md"
        proj_dir = project_root / name
        has_ctx = (vault / ctx_rel).is_file()
        has_dir = proj_dir.is_dir() and any(proj_dir.iterdir())
        if not has_ctx and not has_dir:
            continue
        targets = []
        if has_ctx:
            targets.append(f"`{ctx_rel}`")
        if has_dir:
            targets.append(f"`03-项目/{name}/`")
        repo_hint = f"（Git：`{'` / `'.join(repos)}`）" if repos else ""
        lines.append(f"- **{name}**{repo_hint}：{'、'.join(targets)}")
    return lines or ["- （暂无项目）"]


def update_vault_index(vault: Path) -> Path:
    """Regenerate the Vault root routing index without machine-specific paths."""
    vault = Path(vault)
    pref_dir = vault / "01-个人偏好"
    pref_files = sorted(pref_dir.rglob("*.md")) if pref_dir.is_dir() else []
    by_name = {path.name: path for path in pref_files}

    sections = [
        "# Obsidian 知识库索引",
        "",
        "> 访问兜底：优先通过 Obsidian MCP 按相对路径读取；若 MCP 不可用，直接读取本地目录 `~/Documents/Obsidian Vault`（Windows：`%USERPROFILE%\\Documents\\Obsidian Vault`）下对应路径。",
        "",
        "## 必读规范（所有会话均需先读）",
        "",
    ]
    if "沟通与分析.md" in by_name:
        rel = by_name["沟通与分析.md"].relative_to(vault).as_posix()
        sections.append(f"- `{rel}`：所有对话、提问回复、问题分析与结论汇报均需遵守。")
    else:
        sections.append("- （暂无必读规范）")

    sections.extend([
        "",
        "## 按需查阅索引（仅在命中对应触发条件/项目时通过 Obsidian MCP 读取，禁止全量读取）",
        "",
        "### 01-个人偏好（按触发条件选读）",
        "",
        "| 触发条件（何时需要读） | 需读取的文档 |",
        "|---|---|",
    ])

    handled = {"沟通与分析.md"}
    table_rows = 0

    # Couple coding and testing in single-agent sessions so running/testing never misses test rules.
    code_test_docs = [
        f"`{by_name[name].relative_to(vault).as_posix()}`"
        for name in ("编码与交付.md", "测试与验证.md")
        if name in by_name
    ]
    if code_test_docs:
        sections.append(f"| 开发、写代码、改脚本、调试、测试、长任务运行或验证 | {'、'.join(code_test_docs)} |")
        handled.update(("编码与交付.md", "测试与验证.md"))
        table_rows += 1

    preset_triggers = (
        ("协作与文档偏好.md", "写方案、设计文档、周报、总结或整理知识库"),
        ("学习方法.md", "学习新引擎/库或阅读复杂源码"),
    )
    for filename, trigger in preset_triggers:
        if filename in by_name:
            rel = by_name[filename].relative_to(vault).as_posix()
            sections.append(f"| {trigger} | `{rel}` |")
            handled.add(filename)
            table_rows += 1

    for path in pref_files:
        if path.name in handled:
            continue
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            continue
        rel = path.relative_to(vault).as_posix()
        trigger = _extract_trigger_condition(path, text).replace("|", "/")
        sections.append(f"| {trigger} | `{rel}` |")
        table_rows += 1

    if not table_rows:
        sections.append("| （暂无按需偏好） | - |")
    sections.append("")

    sections.extend(["### 03-项目（按 Git 项目名检索）", ""])
    sections.extend(_render_project_index(vault))
    sections.append("")

    target = vault / "INDEX.md"
    target.write_text("\n".join(sections).rstrip() + "\n", encoding="utf-8")
    return target


def parse_markdown(text: str):
    try:
        import frontmatter
        post=frontmatter.loads(text); metadata=dict(post.metadata); body=post.content
    except ImportError:
        metadata={}; body=text
        if body.startswith("---\n") and "\n---\n" in body[4:]:
            end=body.find("\n---\n",4); header=body[4:end]
            for line in header.splitlines():
                if ":" in line:
                    k,v=line.split(":",1); metadata[k.strip()]=v.strip().strip("'\"")
            body=body[end+5:]
    try:
        from markdown_it import MarkdownIt
        tokens=MarkdownIt().parse(body)
        headings=[t.content for t in tokens if t.type=="inline" and t.level==1]
    except ImportError: headings=re.findall(r"^#{1,6}\s+(.+)$",body,re.M)
    return metadata,body,headings


def clean_body(text: str) -> str:
    _,body,_=parse_markdown(text)
    body=SCAFFOLD.sub("",body)
    body=re.sub(r"^Script completed.*?Output:\s*", "", body, flags=re.S|re.I)
    body=re.sub(r"^Warning: truncated output[^\n]*\n", "", body, flags=re.M|re.I)
    body=re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", body)
    body=re.sub(r"\n{3,}","\n\n",body)
    return body.strip()


def _format_steps(text: str, default: str = "无") -> str:
    raw = (text or "").strip()
    if not raw:
        return default
    # Remove inline message ID citations like [7053ca92] from human section
    raw = re.sub(r"\s*\[[0-9a-fA-F_-]{6,}\]", "", raw)
    # If already multiline numbered or bulleted, normalize each line
    if "\n" in raw:
        lines = [line.strip() for line in raw.splitlines() if line.strip() and line.strip() not in {"---", "***"}]
        if any(re.match(r"^\d+[.、)]\s*", line) for line in lines):
            lines = [re.sub(r"^\d+[.、)]\s*", "", line) for line in lines]
            return "\n".join(f"{idx}. {line}" for idx, line in enumerate(lines, 1))
        return "\n".join(lines)
    # Split inline numbered items like "1) ... 2) ..." or "（1）...（2）..." or "(1)... (2)..." or "1. ... 2. ..."
    parts = re.split(r"(?:^|\s*[；;。]\s*|\s+)(?:\(?[1-9]\)|（[1-9]）|[1-9]\.)\s*", raw)
    parts = [p.strip(" ；;。") for p in parts if p and p.strip(" ；;。")]
    if len(parts) > 1:
        return "\n".join(f"{idx}. {p}。" if not p.endswith(("。", "！", "？", ".", "!", "?")) else f"{idx}. {p}" for idx, p in enumerate(parts, 1))
    return raw


def render_candidate(item, date: str) -> str:
    fm={"date":date,"status":"待审核","kind":item.kind,"origin":", ".join(item.origins),"project":item.project or ""}
    if getattr(item, "target_note", ""):
        fm["target_note"] = item.target_note
    decision=item.comparison_decision or "ADD"
    notes=", ".join(f"[[{Path(p).stem}]]" for p in item.related_note_paths) or "无关联既有笔记"
    if item.kind == "project" and (getattr(item, "needs_project_review", False) or decision == "REVIEW"):
        suspects="、".join(getattr(item, "candidate_projects", []) or []) or "需人工确认"
        comparison_line = (f"> **知识库对比**：项目归属待审核 —— 疑似既有项目：{suspects}；请确认或修改 frontmatter 的 `project:` 字段后审核通过。\n"
                           f"> **本次新增/变更**：{item.description or item.progress or item.slug_title}")
    elif decision == "UPDATE" and item.comparison_reason:
        comparison_line = f"> **知识库对比**：更新既有笔记 —— {item.comparison_reason}\n> **本次新增/变更**：{item.description or item.question or item.preference or item.slug_title}"
    else:
        comparison_line = "> **知识库对比**：全新条目（知识库尚无同主题记录）"
    comparison_tail=f"已有内容对比：{decision}；{item.comparison_reason or '尚无相似既有笔记'}，关联笔记：{notes}。"
    ai_details=f"- **技术锚点**：{item.ai_context.strip()}\n" if getattr(item,"ai_context","").strip() else ""
    if item.kind == "project_context":
        project=item.project or item.title
        location=_format_steps(item.description or "暂无记录。","暂无记录。")
        architecture=_format_steps(item.body or "暂无记录。","暂无记录。")
        decisions=_format_steps(item.final_solution or "暂无记录。","暂无记录。")
        if item.delivery_status and item.delivery_status.strip():
            stage=f"- **当前阶段**：{item.delivery_status.strip()}\n- **核心预期**：{item.progress.strip() if item.progress and item.progress.strip() else '暂无记录。'}"
        else:
            stage=_format_steps(item.progress, "暂无记录。")
        scope=_format_steps(item.scope or "暂无记录。","暂无记录。")
        rejected=_format_steps(item.rejected_solutions,"未见否决方案")
        body=(f"# {project} - 项目上下文\n\n"
              f"## 项目定位与初衷\n{location}\n\n"
              f"## 核心架构\n{architecture}\n\n"
              f"## 核心设计决策（为什么这么做）\n{decisions}\n\n"
              f"## 当前阶段与核心预期\n{stage}\n\n"
              f"## 代码目录与相关文档\n- **代码入口**：{scope}\n"
              f"- **已否决方案与原因（按需读取）**：03-项目/项目上下文/{project}/否决项.md\n\n"
              f"## 已否决方案（将同步至否决项.md）\n{rejected}\n\n"
              f"---\n\n## AI 检索与来源（人审可略过）\n"
              f"{ai_details}- **来源**：{_source(item)}\n")
    elif item.kind == "project":
        proj_prefix = f"{item.project}：" if item.project and not (item.slug_title or "").startswith(item.project) else ""
        title=f"{proj_prefix}{item.slug_title}"
        status_line=f"\n> **交付状态**：{item.delivery_status.strip()}" if getattr(item,"delivery_status","").strip() else ""
        desc=_format_steps(item.description, "暂无描述")
        final_sol=_format_steps(item.final_solution, "现有证据未能确认最终方案。")
        rejected_sol=_format_steps(item.rejected_solutions, "未见否决方案。")
        prog=_format_steps(item.progress, "暂无进展记录。")
        body=(f"# {title}\n\n"
              f"{comparison_line}{status_line}\n\n"
              f"## 1. 问题描述\n{desc}\n\n"
              f"## 2. 问题方案\n"
              f"### 最终方案\n{final_sol}\n\n"
              f"### 否决方案\n{rejected_sol}\n\n"
              f"## 3. 问题进展\n{prog}\n\n"
              f"---\n\n"
              f"## 4. AI 检索与来源与已有知识对比（人审可略过）\n"
              f"{ai_details}"
              f"- **会话证据时间**：{_evidence_period(item)}\n"
              f"- **来源明细**：{_source(item)}（{comparison_tail}）\n")
    elif item.kind == "knowledge":
        q=_format_steps(item.question, item.slug_title)
        ans=_format_steps(item.answer, "暂无解答。")
        body=(f"# 主题：{item.slug_title}\n\n"
              f"{comparison_line}\n\n"
              f"## 问题\n{q}\n\n"
              f"## 解答\n{ans}\n\n"
              f"---\n\n"
              f"## AI 检索与来源（人审可略过）\n"
              f"{ai_details}"
              f"- **来源**：{_source(item)}（{comparison_tail}）\n")
    else:
        quote=next((_evidence_quote(e.quote) for e in item.evidence if e.role=="user" and _evidence_quote(e.quote)), "未保留可安全引用的完整用户原话。")
        body=(f"# 个人偏好：{item.slug_title}\n\n"
              f"{comparison_line}\n\n"
              f"- **主题**：{item.topic}\n"
              f"- **偏好**：{item.preference}\n"
              f"- **适用**：{item.scope}\n\n"
              f"---\n\n"
              f"## AI 检索与来源（人审可略过）\n"
              f"- **用户原话**：“{quote}”\n"
              f"- **来源**：{_source(item)}（{comparison_tail}）\n")
    try:
        import frontmatter
        result=frontmatter.dumps(frontmatter.Post(body,**fm))
        return result if result.endswith("\n") else result+"\n"
    except ImportError:
        import yaml
        return "---\n"+yaml.safe_dump(fm,allow_unicode=True,sort_keys=False)+"---\n\n"+body


def _week_info(ref_date: str):
    value = datetime.fromisoformat(ref_date[:10]).date()
    monday = value - timedelta(days=value.weekday())
    sunday = monday + timedelta(days=6)
    year, week, _ = monday.isocalendar()
    return monday, sunday, f"{year}-W{week:02d}", f"{monday:%m.%d}-{sunday:%m.%d}"


def _is_item_done(title: str, status: str, progress: str) -> bool:
    combined = f"{title} {status} {progress}"
    if any(k in combined for k in ("停在", "卡在", "未完成", "待办", "待执行", "待确认", "排查验证中", "未提交代码")):
        return False
    return bool(re.search(r"完成|已修复|已通过|已交付|已合并|已实现|已推送|已提交|已落地|已回退", combined))


def _weekly_project_entries(body: str):
    """Parse existing `## <project>` sections and their bullet items from a weekly doc."""
    projects = {}
    title_match = re.search(r"(?m)^# (.+?) 周报 \d{4}-W\d{2}", body)
    blocks = [(m.group(1), m.group(2)) for m in re.finditer(r"(?ms)^## (?!本周完成与待办总览|已完成（做了什么）|未完成/遗留（什么没做）|AI 检索与来源)([^\n]+)\n(.*?)(?=^## |\Z)", body)]
    if title_match and not blocks:
        project_name = title_match.group(1).strip()
        sections = re.split(r"(?m)^## (?:已完成（做了什么）|未完成/遗留（什么没做）)\s*$", body)
        completed = sections[1] if len(sections) > 1 else ""
        pending = sections[2] if len(sections) > 2 else ""
        blocks = [(project_name, f"**已完成（做了什么）**\n{completed}\n**未完成/遗留（什么没做）**\n{pending}")]
    for proj, content in blocks:
        proj = proj.strip()
        done_list, pending_list = [], []
        mode = "done"
        for line in content.splitlines():
            s = line.strip()
            if s.startswith(("**已完成", "### 已完成")):
                mode = "done"
                continue
            if s.startswith(("**未完成", "### 未完成")):
                mode = "pending"
                continue
            m = re.match(r"^(?:-|###)\s+(.+?)\s*<!--\s*topic:([0-9a-f]+):(\d+)\s*-->$", s)
            if m:
                label, key, count = m.group(1).strip(), m.group(2), int(m.group(3))
                # strip trailing （持续优化） to get base title
                base = re.sub(r"（持续优化）$", "", label).strip()
                target = done_list if mode == "done" else pending_list
                target.append({"key": key, "title": base, "count": count})
            elif line.startswith("- ") and "暂无" not in s and not re.match(r"^-\s+\*\*(?:AI 检索上下文|问题描述|解决方案|当前进展|交付状态)\*\*", s):
                base = re.sub(r"（持续优化）$", "", s[2:].strip()).strip()
                base = re.sub(r"^\*\*(.+?)\*\*.*$", r"\1", base).strip()
                key = hashlib.sha1(f"{proj}\0{base}".casefold().encode("utf-8")).hexdigest()[:12]
                target = done_list if mode == "done" else pending_list
                target.append({"key": key, "title": base, "count": 1})
        projects[proj] = {"done": done_list, "pending": pending_list}
    # Keep detail bodies for entries not replaced by this update.
    topic_end_re = r"(?=^(?:### |-(?!\s+\*\*(?:问题描述|解决方案|当前进展|交付状态|AI 检索上下文)\*\*))|^## |^\*\*(?:已完成|未完成)|^---\s*$|\Z)"
    for m in re.finditer(rf"(?ms)^(?:-|###) (?P<label>.+?) <!-- topic:(?P<key>[0-9a-f]+):\d+ -->\n(?P<detail>.*?){topic_end_re}", body):
        for data in projects.values():
            for bucket in ("done", "pending"):
                for entry in data[bucket]:
                    if entry["key"] == m.group("key"):
                        entry["detail"] = m.group("detail").rstrip()
    return projects


def _week_stats(text: str, filename: str = ""):
    _, body, _ = parse_markdown(text)
    parsed = _weekly_project_entries(body)
    projects = list(parsed.keys())
    completed, pending = [], []
    for proj, data in parsed.items():
        for entry in data["done"]:
            suffix = "（持续优化）" if entry["count"] > 1 else ""
            completed.append(f"{proj} / {entry['title']}{suffix}")
        for entry in data["pending"]:
            suffix = "（持续优化）" if entry["count"] > 1 else ""
            pending.append(f"{proj} / {entry['title']}{suffix}")
    match = re.search(r"项目周报-(\d{4}-W\d{2})（(\d{2}\.\d{2}-\d{2}\.\d{2})）", filename or text)
    return (match.group(1) if match else "未知周期", match.group(2) if match else "日期待补", projects, completed, pending)


def _history_title(project: str, title: str) -> str:
    if project == "feishu_knowledge_bot" and "限流" in title and "重试" in title:
        return "大模型限流重试机制"
    return title


def _format_history_section(week: str, span: str, projects: List[str], completed: List[str], pending: List[str], marker: str = "") -> str:
    head = f"{marker}\n### {week}（{span}）" if marker else f"### {week}（{span}）"
    lines = [
        head,
        f"- **涉及项目**：{'、'.join(projects) or '无'}",
        "- **已完成/做了什么**：",
    ]
    if completed:
        lines.extend(f"  - {item}" for item in completed)
    else:
        lines.append("  - 无")
    lines.append("- **未完成/遗留/什么没做**：")
    if pending:
        lines.extend(f"  - {item}" for item in pending)
    else:
        lines.append("  - 无")
    return "\n".join(lines)


def _refresh_project_history(vault: Path) -> Path:
    folder = Path(vault) / "03-项目"
    folder.mkdir(parents=True, exist_ok=True)
    docs = sorted(set(folder.glob("项目周报-*.md")) | set(folder.glob("*/项目周报-*.md")), key=lambda p: (p.name, str(p.parent)))
    history_path = folder / "项目历史总览.md"
    old = history_path.read_text(encoding="utf-8") if history_path.exists() else ""
    prev = re.search(r"<!-- history-current-week:(\d{4}-W\d{2}) -->", old)
    previous_week = prev.group(1) if prev else ""
    history_items = {}
    archive_records = set()
    for match in re.finditer(r"(?m)^\s*-\s+([^\n]+?)\s*$", old):
        value = match.group(1).strip()
        archived = re.match(r"(\d{4}-W\d{2}) / (.+?) / (.+)$", value)
        if archived:
            archive_records.add(tuple(archived.groups()))
        if " / " in value:
            project, title = value.split(" / ", 1)
            title = re.sub(r"（持续优化）$", "", title).strip()
            title = _history_title(project, title)
            key = (project, title)
            history_items[key] = max(history_items.get(key, 0), 2 if "（持续优化）" in value else 1)
    archived_docs = []
    grouped_docs = {}
    for doc in docs:
        grouped_docs.setdefault(doc.parent, []).append(doc)
    for project_docs in grouped_docs.values():
        archived_docs.extend(sorted(project_docs, key=lambda p: p.name)[:-10])
    archive_lines = set(archive_records)
    repeated_this_week = set()
    latest_week = ""
    for doc in docs:
        doc_week, _, _, completed, pending = _week_stats(doc.read_text(encoding="utf-8"), doc.name)
        latest_week = max(latest_week, doc_week)
        for value in completed + pending:
            project, title = value.split(" / ", 1)
            title = re.sub(r"（持续优化）$", "", title).strip()
            title = _history_title(project, title)
            key = (project, title)
            if "（持续优化）" in value or key in repeated_this_week or (key in history_items and doc_week != previous_week):
                history_items[key] = 2
            else:
                history_items[key] = max(history_items.get(key, 0), 1)
            repeated_this_week.add(key)
            if doc in archived_docs:
                week = _week_stats(doc.read_text(encoding="utf-8"), doc.name)[0]
                archive_lines.add((week, project, title))
    # The history is a compact ledger; weekly detail stays in the weekly documents.
    ledger = {}
    for (project, title), count in history_items.items():
        ledger[(project, title)] = max(count, 1)
    existing = f"# 项目历史总览\n\n<!-- history-current-week:{latest_week or previous_week} -->\n\n## 已归档简明记录\n"
    existing += "".join(f"- {week} / {project} / {title}\n" for week, project, title in sorted(archive_lines))
    existing += "\n## 当前及历史需求与 Bug 简明记录\n"
    existing += "".join(f"- {project} / {title}{'（持续优化）' if count > 1 else ''}\n" for (project, title), count in sorted(ledger.items()))
    history_path.write_text(existing.strip() + "\n", encoding="utf-8")
    return history_path


def _doc_week(path: Path) -> str:
    match = re.search(r"项目周报-(\d{4}-W\d{2})", path.name)
    return match.group(1) if match else ""


def rollover_weekly_project_docs(vault: Path, current_week: str) -> List[Path]:
    """Archive and remove every weekly report older than the active ISO week."""
    folder = Path(vault) / "03-项目"
    docs = sorted(set(folder.glob("项目周报-*.md")) | set(folder.glob("*/项目周报-*.md"))) if folder.exists() else []
    removed = [doc for doc in docs if _doc_week(doc) and _doc_week(doc) < current_week]
    if removed:
        history_path = folder / "项目历史总览.md"
        old = history_path.read_text(encoding="utf-8") if history_path.exists() else ""
        records = set()
        for doc in removed:
            week, span, _, completed, pending = _week_stats(doc.read_text(encoding="utf-8"), doc.name)
            for value in completed + pending:
                project, title = value.split(" / ", 1)
                records.add((week, project, _history_title(project, re.sub(r"（持续优化）$", "", title).strip())))
        prefix = old.split("## 当前及历史需求与 Bug 简明记录", 1)[0]
        if "## 已归档简明记录" not in prefix:
            prefix += "## 已归档简明记录\n"
        prefix = prefix.rstrip() + "\n" + "".join(f"- {week} / {project} / {title}\n" for week, project, title in sorted(records))
        tail = "## 当前及历史需求与 Bug 简明记录" + old.split("## 当前及历史需求与 Bug 简明记录", 1)[1] if "## 当前及历史需求与 Bug 简明记录" in old else ""
        history_path.parent.mkdir(parents=True, exist_ok=True)
        history_path.write_text(prefix.rstrip() + "\n\n" + tail, encoding="utf-8")
        for doc in removed:
            doc.unlink(missing_ok=True)
    if removed or folder.exists():
        _refresh_project_history(vault)
        update_vault_index(vault)
    return removed


def prune_weekly_project_docs(vault: Path, max_keep: int = 10, current_week: Optional[str] = None) -> List[Path]:
    if current_week:
        return rollover_weekly_project_docs(vault, current_week)
    folder = Path(vault) / "03-项目"
    docs = sorted(folder.glob("项目周报-*.md"), key=lambda p: p.name) if folder.exists() else []
    by_project = {}
    if folder.exists():
        for doc in folder.glob("*/项目周报-*.md"):
            by_project.setdefault(doc.parent, []).append(doc)
    removed = []
    for project_docs in by_project.values():
        ordered = sorted(project_docs, key=lambda p: p.name)
        removed.extend(ordered[:max(0, len(ordered) - max_keep)])
    removed.extend(docs[:max(0, len(docs) - max_keep)])
    # Record the soon-to-be-removed summaries before deleting their source files.
    if removed:
        _refresh_project_history(vault)
    for doc in removed:
        doc.unlink(missing_ok=True)
    _refresh_project_history(vault)
    return removed


def write_weekly_project_items(vault: Path, items: List, ref_date: str, current_week: Optional[str] = None) -> Path:
    folder = Path(vault) / "03-项目"
    folder.mkdir(parents=True, exist_ok=True)
    _, _, week, span = _week_info(ref_date)
    grouped = {}
    for item in items:
        project = (item.project or "未分类项目").strip()
        if project == "飞书知识库机器人":
            project = "feishu_knowledge_bot"
        title = (item.slug_title or item.title).strip()
        # Strip leading project prefix from title if present
        if title.startswith(f"{project}：") or title.startswith(f"{project} "):
            title = title[len(project) + 1:].strip()
        key = hashlib.sha1(f"{project}\0{title}".casefold().encode("utf-8")).hexdigest()[:12]
        done = getattr(item, "weekly_done", None)
        if done is None:
            done = _is_item_done(title, getattr(item, "delivery_status", ""), getattr(item, "progress", ""))
        safe_project = re.sub(r'[<>:"/\\|?*]', "_", project).strip(" .") or "未分类项目"
        path = folder / safe_project / f"项目周报-{week}（{span}）.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        if project not in grouped:
            existing = path.read_text(encoding="utf-8") if path.exists() else ""
            _, body, _ = parse_markdown(existing)
            existing_ai = {}
            ai_sec = re.search(r"(?ms)^## AI 检索与来源（人审可略过）\s*\n(.*)$", body)
            if ai_sec:
                for am in re.finditer(r"(?m)^-\s+\*\*(.+?)\*\*：\s*(.+)$", ai_sec.group(1)):
                    existing_ai[am.group(1).strip()] = am.group(2).strip()
            grouped[project] = {"path": path, "items": _weekly_project_entries(body), "ai": existing_ai}
        pdata = grouped[project]["items"].setdefault(project, {"done": [], "pending": []})
        detail_lines = [
            ("问题描述", getattr(item, "description", "")),
            ("解决方案", getattr(item, "final_solution", "")),
            ("当前进展", getattr(item, "progress", "")),
            ("交付状态", getattr(item, "delivery_status", "")),
        ]
        rendered_detail = []
        for label, value in detail_lines:
            if value and value.strip():
                parts = value.strip().splitlines()
                multiline = len(parts) > 1 or bool(re.match(r"^\s*1[.、]", parts[0]))
                if multiline:
                    rendered_detail.append(f"- **{label}**：")
                    normalized = [re.sub(r"^\s*\d+[.、)]\s*", "", part.strip()) for part in parts if part.strip()]
                    rendered_detail.extend(f"  {idx}. {part}" for idx, part in enumerate(normalized, 1))
                else:
                    rendered_detail.append(f"- **{label}**：{parts[0].strip()}")
        detail = "\n".join(rendered_detail)
        if not detail:
            detail = "- **问题描述**：暂无描述"

        # Check if topic already exists in done or pending
        existing_entry = None
        for bucket in ("done", "pending"):
            for e in list(pdata[bucket]):
                if e["key"] == key or e["title"] == title:
                    existing_entry = e
                    pdata[bucket].remove(e)
                    break
            if existing_entry:
                break
        count = (existing_entry["count"] + 1) if existing_entry else 1
        target_bucket = "done" if done else "pending"
        pdata[target_bucket].append({"key": key, "title": title, "count": count, "detail": detail})
        if getattr(item, "ai_context", "").strip():
            grouped[project]["ai"][title] = item.ai_context.strip()

    written = []
    for project, data in grouped.items():
        projects, path = data["items"], data["path"]
        out_lines = [f"# {project} 周报 {week}（{span}）", "", "## 本周完成与待办总览", "", f"### {project}"]
        pdata = projects[project]
        for label, bucket in (("完成", "done"), ("待办/遗留", "pending")):
            if pdata[bucket]:
                out_lines.extend(f"- **{label}**：{e['title']}{'（持续优化）' if e['count'] > 1 else ''}" for e in pdata[bucket])
            else:
                out_lines.append(f"- **{label}**：暂无")
        out_lines.extend(["", "## 已完成（做了什么）"])
        if pdata["done"]:
            for e in pdata["done"]:
                suffix = "（持续优化）" if e["count"] > 1 else ""
                out_lines.append("")
                out_lines.append(f"### {e['title']}{suffix} <!-- topic:{e['key']}:{e['count']} -->")
                out_lines.append(e.get("detail") or "- **问题描述**：暂无描述")
        else:
            out_lines.append("- 暂无")
        out_lines.extend(["", "## 未完成/遗留（什么没做）"])
        if pdata["pending"]:
            for e in pdata["pending"]:
                suffix = "（持续优化）" if e["count"] > 1 else ""
                out_lines.append("")
                out_lines.append(f"### {e['title']}{suffix} <!-- topic:{e['key']}:{e['count']} -->")
                out_lines.append(e.get("detail") or "- **问题描述**：暂无描述")
        else:
            out_lines.append("- 暂无")
        out_lines.extend(["", "---", "", "## AI 检索与来源（人审可略过）"])
        out_lines.extend(f"- **{title}**：{context}" for title, context in sorted(data["ai"].items()))
        path.write_text("\n".join(out_lines).rstrip() + "\n", encoding="utf-8")
        written.append(path)
    prune_weekly_project_docs(vault, current_week=current_week or week)
    return written[0] if written else folder


def migrate_legacy_weekly_doc(vault: Path, source_path: Path) -> List[Path]:
    """Read a legacy merged weekly report and write per-project copies under vault."""
    from types import SimpleNamespace

    source_path = Path(source_path)
    text = source_path.read_text(encoding="utf-8-sig")
    _, body, _ = parse_markdown(text)
    match = re.search(r"(\d{4})-W(\d{2})", source_path.name)
    if not match:
        match = re.search(r"(\d{4})-W(\d{2})", text)
    if not match:
        raise ValueError(f"Cannot determine ISO week from {source_path}")
    monday = date.fromisocalendar(int(match.group(1)), int(match.group(2)), 1)
    items = []
    for section in re.finditer(r"(?ms)^## (?!本周完成与待办总览)([^\n]+)\n(.*?)(?=^## |\Z)", body):
        project, content = section.group(1).strip(), section.group(2)
        mode = "done"
        for entry in re.finditer(r"(?ms)^- (?P<title>.+?)(?:\s+<!-- topic:[^>]+ -->)?\n(?P<detail>.*?)(?=^- |^\*\*(?:已完成|未完成)|^## |\Z)", content):
            markers = list(re.finditer(r"(?m)^(?:\*\*(已完成|未完成)[^\n]*\*\*|## (已完成|未完成))", content[:entry.start()]))
            if markers:
                last_marker = markers[-1]
                mode = "pending" if (last_marker.group(1) or last_marker.group(2)) == "未完成" else "done"
            title = entry.group("title").strip()
            if title == "暂无":
                continue
            details = {"问题描述":"", "解决方案":"", "当前进展":"", "交付状态":""}
            ai_context = ""
            current = None
            for line in entry.group("detail").splitlines():
                m = re.match(r"^\s+- \*\*(问题描述|解决方案|当前进展|交付状态|AI 检索上下文)\*\*：\s*(.*)$", line)
                if m:
                    current = m.group(1)
                    if current == "AI 检索上下文": ai_context = m.group(2)
                    else: details[current] = m.group(2)
                elif current and line.startswith("    "):
                    if current == "AI 检索上下文": ai_context += "\n" + line.strip()
                    else: details[current] += "\n" + line.strip()
            items.append(SimpleNamespace(kind="project", project=project, title=title, slug_title=title,
                description=details["问题描述"], final_solution=details["解决方案"], progress=details["当前进展"],
                delivery_status=details["交付状态"], ai_context=ai_context, body=""))
            items[-1].weekly_done = mode == "done"
    write_weekly_project_items(vault, items, monday.isoformat())
    return sorted((Path(vault) / "03-项目").glob("*/项目周报-*.md"), key=lambda p: str(p))
