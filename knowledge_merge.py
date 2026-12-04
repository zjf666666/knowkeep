"""Route approved Markdown to topic notes and apply the saved routing plan."""

import json
import re
import stat
from pathlib import Path, PureWindowsPath

NON_TOPIC = re.compile(r"增量候选-|项目进展候选-|^Pi协作规则$|总览$|索引$|导航$|首页$|使用说明$")


def split_entries(kind, content):
    patterns = {
        "个人偏好": r"(?m)^\*\*主题\*\*[：:]",
        "个人想法": r"(?m)^\d+\. ",
        "主题知识": r"(?m)^(#{1,6})[ \t]+",
        "项目进展": r"(?m)^(#{1,6})[ \t]+",
    }
    matches = []
    fence = ""
    offset = 0
    for line in content.splitlines(keepends=True):
        delimiter = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
        if delimiter:
            if not fence:
                fence = delimiter[1]
            elif delimiter[1].startswith(fence) and not delimiter[2].strip():
                fence = ""
        elif not fence:
            match = re.match(patterns[kind], line)
            if match:
                matches.append((offset, len(match[1]) if kind in ("主题知识", "项目进展") else 0))
        offset += len(line)
    if kind in ("主题知识", "项目进展") and matches:
        level = min(depth for _, depth in matches)
        matches = [(start, depth) for start, depth in matches if depth == level]
    if not matches:
        return "", [content.strip()]
    starts = [start for start, _ in matches] + [len(content)]
    entries = [content[start:end].strip() for start, end in zip(starts, starts[1:])]
    return content[:starts[0]].strip(), entries


def is_link(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def topic_path(folder, relative):
    parts = relative.split("/")
    if any(not part or part in (".", "..") or "\\" in part or ":" in part for part in parts):
        raise ValueError("主题笔记路径无效")
    target = folder.joinpath(*parts)
    if target.suffix.lower() != ".md" or any(
        is_link(path) for path in [target, *target.parents[:len(parts)]]
    ):
        raise ValueError("主题笔记路径无效")
    return target


def inventory(folder, excluded):
    notes = []
    if is_link(folder):
        raise ValueError("正式知识目录不能是链接")
    for path in sorted(folder.rglob("*.md")):
        if path == excluded or NON_TOPIC.search(path.stem):
            continue
        relative = path.relative_to(folder).as_posix()
        if any(is_link(item) for item in [path, *path.parents[:len(path.relative_to(folder).parts)]]):
            continue
        if path.is_file():
            with path.open(encoding="utf-8-sig") as stream:
                content = stream.read(12000)
                if re.search(r"(?m)^type:[ \t]*preference-index[ \t]*$", content):
                    continue
                headings = re.findall(r"(?m)^(?:#{1,6} +|\*\*主题\*\*[：:])(.+)", content)
                scopes = re.findall(r"(?m)^- (?:适用：|\*\*范围\*\*：)(.+)", content)
            notes.append({"id": len(notes) + 1, "path": relative, "headings": headings[:24], "scopes": scopes[:24]})
    return notes


def new_topic(title):
    if (not isinstance(title, str) or not 1 <= len(title) <= 80 or title != title.strip()
            or title.startswith(".") or title.endswith(".") or title.lower().endswith(".md")
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', title)
            or NON_TOPIC.search(title) or PureWindowsPath(title + ".md").is_reserved()):
        raise ValueError("模型返回了无效的主题标题")
    return title + ".md"


def route_entries(folder, kind, entries, excluded, ask):
    notes = inventory(folder, excluded)
    routes = ask(kind, entries, notes)
    if not isinstance(routes, list):
        raise ValueError("模型未返回归档列表")
    existing = {note["id"]: note["path"] for note in notes}
    by_name = {Path(note["path"]).name.casefold(): note["path"] for note in notes}
    assignments = {}
    new_names = {}
    for route in routes:
        if not isinstance(route, dict):
            raise ValueError("归档条目格式无效")
        entry = route.get("entry")
        if type(entry) is not int or not 1 <= entry <= len(entries) or entry in assignments:
            raise ValueError("归档条目编号无效或重复")
        if set(route) == {"entry", "note"} and type(route["note"]) is int and route["note"] in existing:
            relative, create = existing[route["note"]], False
        elif set(route) == {"entry", "title"}:
            filename = new_topic(route["title"])
            relative = by_name.get(filename.casefold())
            create = relative is None
            if create:
                relative = new_names.setdefault(filename.casefold(), filename)
                if topic_path(folder, relative).exists():
                    raise ValueError("新主题与现有文件冲突")
        else:
            raise ValueError("模型返回了未知的目标笔记")
        assignments[entry] = (relative, create)
    if len(assignments) != len(entries):
        raise ValueError("归档结果未覆盖全部已审核条目")
    return [assignments[number] for number in range(1, len(entries) + 1)]


def load_or_plan(plan_path, digest, parts, vault, folders, excluded, ask, atomic_write):
    if plan_path.exists():
        saved = json.loads(plan_path.read_text(encoding="utf-8"))
        if saved["digest"] == digest:
            return saved["routes"]
        if saved["started"]:
            raise RuntimeError("候选在归档开始后已修改，请先核对已经写入的主题笔记")
    plan = {}
    for kind, content in parts.items():
        _, entries = split_entries(kind, content)
        plan[kind] = route_entries(vault / folders[kind], kind, entries, excluded, ask)
    plan_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(plan_path, json.dumps({"digest": digest, "routes": plan, "started": False}, ensure_ascii=False))
    return plan


def prepare_writes(plan, parts, vault, folders, intro, source, marker):
    writes = {}
    for kind, content in parts.items():
        preamble, entries = split_entries(kind, content)
        grouped = {}
        for entry, (relative, create) in zip(entries, plan[kind], strict=True):
            grouped.setdefault((relative, create), []).append(entry)
        for (relative, create), blocks in grouped.items():
            target = topic_path(vault / folders[kind], relative)
            current = target.read_bytes() if target.exists() else None
            previous = current.decode("utf-8-sig") if current is not None else ""
            addition = "\n\n".join(filter(None, (
                marker, intro, preamble, *blocks, f"审核来源：`{source}`",
            ))) + "\n"
            if marker in previous.splitlines():
                if addition not in previous:
                    raise RuntimeError(f"已归档内容发生变化：{target.name}")
                writes[target] = current, current
                continue
            if create != (current is None):
                raise RuntimeError(f"主题笔记在归档期间发生变化：{target.name}")
            prefix = (f"# {target.stem}\n\n".encode("utf-8") if create else
                      current + (b"" if current.endswith(b"\n\n") else
                                 b"\n" if current.endswith(b"\n") else b"\n\n"))
            writes[target] = current, prefix + addition.encode("utf-8")
    return writes
