"""Index existing vault notes and validate candidate comparison decisions."""

import re
from knowledge_merge import inventory, topic_path

KINDS = {
    "preferences": "01-个人偏好",
    "knowledge": "02-主题知识",
    "ideas": "03-想法与问题",
    "projects": "04-项目",
}
LABELS = {"duplicate": "重复", "supplement": "补充", "conflict": "冲突", "new": "新内容"}


def catalog(vault, excluded):
    notes = []
    for kind, folder in KINDS.items():
        for item in inventory(vault / folder, excluded):
            notes.append({
                "id": len(notes) + 1,
                "kind": kind,
                "path": folder + "/" + item["path"],
                "headings": item["headings"],
                "scopes": item.get("scopes", []),
            })
    return notes


def read_selected(vault, notes, ids):
    if not isinstance(ids, list) or any(type(value) is not int for value in ids):
        raise ValueError("相关笔记 ID 必须是整数数组")
    by_id = {note["id"]: note for note in notes}
    if len(set(ids)) != len(ids) or any(value not in by_id for value in ids):
        raise ValueError("相关笔记 ID 重复或不在索引中")
    selected = []
    for value in ids:
        note = by_id[value]
        path = topic_path(vault, note["path"])
        selected.append({**note, "content": path.read_text(encoding="utf-8-sig")})
    return selected


def validate_comparisons(data, selected):
    """Require one decision per returned item; never silently accept an unreviewed item."""
    records = data.get("comparisons")
    if not isinstance(records, list):
        raise ValueError("缺少 comparisons 数组")
    expected = {(kind, number) for kind in KINDS
                for number, _ in enumerate(data.get(kind, []), 1)}
    by_id = {note["id"]: note for note in selected}
    decisions = {}
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("对比记录必须是对象")
        kind, number = record.get("kind"), record.get("index")
        if not isinstance(kind, str) or type(number) is not int or (kind, number) not in expected:
            raise ValueError("对比记录没有对应的候选")
        key = kind, number
        if key in decisions:
            raise ValueError("候选有重复对比记录")
        decision = record.get("decision")
        ids, reason = record.get("related_ids"), record.get("reason")
        if not isinstance(decision, str) or decision not in LABELS:
            raise ValueError("未知的对比结论")
        if (not isinstance(ids, list) or any(type(value) is not int or value not in by_id for value in ids)
                or len(set(ids)) != len(ids)):
            raise ValueError("对比引用了未读取的笔记")
        if decision != "new" and not ids:
            raise ValueError("重复、补充或冲突必须指向已读取的笔记")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("缺少对比理由")
        links = "、".join("[[" + by_id[value]["path"][:-3] + "]]" for value in ids)
        explanation = LABELS[decision] + "；" + reason.strip()
        if links:
            explanation += "；相关笔记 " + links
        decisions[key] = decision, explanation
    if set(decisions) != expected:
        raise ValueError("部分候选没有完成已有知识对比")
    return decisions


def annotate_source(text, explanation):
    """Keep comparison context inside the existing source field."""
    lines = text.splitlines()
    for number in range(len(lines) - 1, -1, -1):
        if re.match(r"^\s*(?:[-*]|\d+\.)?\s*\*\*来源[^*]*\*\*", lines[number]):
            lines[number] += "（已有内容对比：" + explanation + "）"
            return "\n".join(lines)
    return text.rstrip() + "\n- **来源**：已有内容对比：" + explanation
