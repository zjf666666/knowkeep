import json
import sqlite3
from pathlib import Path
from typing import Iterable, List, Optional
from .config import DB_PATH
from .schemas import Evidence, Session


def load_sqlite(db_path: Path = DB_PATH, since: Optional[str] = None, until: Optional[str] = None) -> List[Session]:
    if not db_path.exists():
        return []
    con = sqlite3.connect(str(db_path)); con.row_factory = sqlite3.Row
    sql = """SELECT c.conversation_id,c.title, m.message_id,m.role,m.text,m.ordinal,m.captured_at_utc
             FROM conversations c JOIN messages m USING(conversation_id)"""
    params = []
    if since:
        sql += " WHERE m.captured_at_utc >= ?"; params.append(since)
    if until:
        sql += (" AND" if params else " WHERE") + " m.captured_at_utc < ?"; params.append(until)
    sql += " ORDER BY c.conversation_id,m.ordinal"
    groups = {}
    for row in con.execute(sql, params):
        group = groups.setdefault(row["conversation_id"], {"title": row["title"], "messages": []})
        text = (row["text"] or "").strip()
        if text and row["role"] in ("user", "assistant"):
            group["messages"].append(Evidence(message_id=str(row["message_id"] or row["ordinal"]), timestamp=row["captured_at_utc"], quote=text[:4000], role=row["role"]))
    con.close()
    return [Session(session_id=k, title=v["title"], origin="Codex", cwd="", messages=v["messages"]) for k,v in groups.items() if v["messages"]]


def load_jsonl(paths: Iterable[Path]) -> List[Session]:
    sessions={}
    for path in paths:
        try: rows=[json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        except (OSError,UnicodeError,json.JSONDecodeError): continue
        is_antigravity=(path.name=="transcript.jsonl" and any(x in str(path).lower() for x in (".gemini","antigravity")))
        if is_antigravity:
            msgs=[]
            for i,row in enumerate(rows):
                if not isinstance(row,dict): continue
                role={"USER_INPUT":"user","PLANNER_RESPONSE":"assistant"}.get(row.get("type"))
                content=row.get("content")
                if role and isinstance(content,str) and content.strip():
                    msgs.append(Evidence(message_id=f"ag-{row.get('step_index',i)}",timestamp=row.get("created_at"),quote=content,role=role))
            sid=path.parts[-4] if len(path.parts)>=4 else path.parent.parent.parent.name
            if msgs:
                sessions[sid]=Session(session_id=sid,title=sid,origin="Antigravity",cwd="",messages=msgs)
            continue
        header=next((r for r in rows if isinstance(r,dict) and r.get("type") in ("session","session_meta")),{})
        meta=header.get("payload",header)
        origin="Codex" if ".codex" in str(path).lower() else "Pi"
        msgs=[]
        def flatten(value):
            if isinstance(value,str): return value
            if isinstance(value,list): return "\n".join(flatten(x) for x in value)
            if isinstance(value,dict):
                if isinstance(value.get("text"),str): return value["text"]
                return "\n".join(flatten(v) for k,v in value.items() if k in ("content","output","message","result"))
            return ""
        for i,row in enumerate(rows):
            msg=row.get("message") or row.get("payload") or row
            if not isinstance(msg,dict): continue
            role=msg.get("role") or row.get("type")
            if role=="response_item" and msg.get("type")=="message": role=msg.get("role")
            if row.get("type")=="response_item" and msg.get("type") in ("function_call_output","custom_tool_call_output"):
                role="tool"
                content=flatten(msg.get("output",msg.get("content","")))
                if content.strip(): msgs.append(Evidence(message_id=str(msg.get("id",i)),timestamp=row.get("timestamp"),quote=content[:5000],role=role))
                continue
            if role=="toolResult": role="tool"
            if role=="tool":
                content=flatten(msg.get("content",msg.get("output",msg.get("result",""))))
                if content.strip(): msgs.append(Evidence(message_id=str(row.get("id",i)),timestamp=row.get("timestamp"),quote=content[:5000],role=role))
                continue
            if role not in ("user","assistant"): continue
            content=msg.get("content",msg.get("text",""))
            if isinstance(content,list): content="\n".join(str(x.get("text","")) for x in content if isinstance(x,dict) and x.get("type") in ("text","input_text","output_text"))
            if isinstance(content,str) and content.strip():
                content=__import__('re').sub(r"(?is)<environment_context.*?</environment_context>|<codex_internal_context.*?</codex_internal_context>","",content).strip()
                if content.startswith(("<environment_context>","<codex_internal_context","# AGENTS.md instructions")): continue
                if content: msgs.append(Evidence(message_id=str(msg.get("id") or row.get("id") or f"msg-{i}"),timestamp=row.get("timestamp"),quote=content[:4000],role=role))
        sid=str(meta.get("session_id",meta.get("id",path.stem)))
        if msgs:
            old=sessions.get(sid)
            if old:
                seen={(e.message_id,e.timestamp) for e in old.messages}
                old.messages.extend(e for e in msgs if (e.message_id,e.timestamp) not in seen)
                old.messages.sort(key=lambda e:e.timestamp or "")
            else: sessions[sid]=Session(session_id=sid,title=str(meta.get("title",path.stem)),origin=origin,cwd=str(meta.get("cwd","")),messages=msgs)
    return list(sessions.values())
