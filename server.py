from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import urlparse
import hashlib
import json
import re
import sqlite3
import secrets
import os

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw_rounds"
DB_PATH = DATA_DIR / "conversations_v2.sqlite3"
OUTPUT_DIR = ROOT / "obsidian_output"
TOKEN_FILE = ROOT / "local_token.txt"
HOST, PORT = "127.0.0.1", 8765
MAX_BODY = 15 * 1024 * 1024


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_token():
    if TOKEN_FILE.exists():
        value = TOKEN_FILE.read_text(encoding="utf-8").strip()
        if value:
            return value
    value = secrets.token_urlsafe(32)
    TOKEN_FILE.write_text(value, encoding="utf-8")
    return value


TOKEN = load_token()


def connect_db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=20)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=20000")
    con.execute("""
        CREATE TABLE IF NOT EXISTS conversations (
            conversation_id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            url TEXT,
            first_seen_utc TEXT NOT NULL,
            last_seen_utc TEXT NOT NULL
        )
    """)
    con.execute("""
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id TEXT NOT NULL,
            message_key TEXT NOT NULL,
            message_id TEXT,
            role TEXT NOT NULL,
            text TEXT NOT NULL,
            ordinal INTEGER NOT NULL,
            captured_at_utc TEXT NOT NULL,
            updated_at_utc TEXT NOT NULL,
            UNIQUE(conversation_id, message_key)
        )
    """)
    con.execute("CREATE INDEX IF NOT EXISTS idx_messages_conv_order ON messages(conversation_id, ordinal, id)")
    con.commit()
    return con


def safe_name(value):
    value = re.sub(r'[\\/:*?"<>|]+', "_", str(value or "Untitled"))
    value = re.sub(r"\s+", " ", value).strip(" ._")
    return value[:90] or "Untitled"


def normalize_message_id(value):
    value = str(value or "").strip()
    match = re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", value, re.I)
    return match.group(0).lower() if match else value[:200]


def message_key(msg):
    mid = normalize_message_id(msg.get("message_id"))
    if mid:
        return "id:" + mid
    # DOM ordinal is the fallback identity. It allows a growing assistant answer
    # to update the same row on later full-transcript snapshots.
    return f"fallback:{msg['role']}:{int(msg.get('ordinal', 0))}"


def rebuild_markdown(con, conversation_id):
    conv = con.execute(
        "SELECT * FROM conversations WHERE conversation_id=?",
        (conversation_id,)
    ).fetchone()
    if not conv:
        return None

    rows = con.execute("""
        SELECT * FROM messages
        WHERE conversation_id=?
        ORDER BY ordinal ASC, id ASC
    """, (conversation_id,)).fetchall()

    title = conv["title"] or "Untitled"
    url = (conv["url"] or "").replace('"', "'")
    lines = [
        "---",
        'source: "chatgpt_web"',
        f'conversation_id: "{conversation_id}"',
        f'url: "{url}"',
        f'first_seen_utc: "{conv["first_seen_utc"]}"',
        f'last_seen_utc: "{conv["last_seen_utc"]}"',
        "tags:",
        "  - ai-conversation",
        "  - source/chatgpt",
        "---",
        "",
        f"# {title}",
        "",
        f"> 当前已采集消息数：{len(rows)}",
        ""
    ]

    for index, row in enumerate(rows, 1):
        lines.extend([
            f"## {index}. {'USER' if row['role'] == 'user' else 'ASSISTANT'}",
            "",
            row["text"],
            "",
            "---",
            ""
        ])

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"{safe_name(title)}_{safe_name(conversation_id[:12])}.md"
    path = OUTPUT_DIR / filename
    temp = path.with_suffix(".md.tmp")
    temp.write_text("\n".join(lines), encoding="utf-8")
    os.replace(temp, path)
    return path


def normalize_payload(payload):
    if not isinstance(payload, dict):
        raise ValueError("JSON body must be an object")
    conversation_id = str(payload.get("conversation_id") or "").strip()
    url = str(payload.get("url") or "")[:3000]
    if not conversation_id:
        raise ValueError("conversation_id is required")

    messages = payload.get("messages")
    if not isinstance(messages, list) or not messages:
        raise ValueError("messages must be a non-empty array")

    cleaned = []
    for index, item in enumerate(messages):
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "").lower()
        text = str(item.get("text") or "").strip()
        if role not in ("user", "assistant") or not text:
            continue
        cleaned.append({
            "role": role,
            "text": text,
            "message_id": normalize_message_id(item.get("message_id")),
            "ordinal": int(item.get("ordinal", index))
        })
    if not cleaned:
        raise ValueError("No valid user/assistant messages")
    return {
        "conversation_id": conversation_id[:300],
        "title": str(payload.get("title") or "Untitled")[:500],
        "url": url,
        "capture_mode": str(payload.get("capture_mode") or "snapshot"),
        "messages": cleaned
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "ChatGPTLocalSync/2.3"

    def log_message(self, fmt, *args):
        print("[HTTP]", fmt % args, flush=True)

    def send_json(self, status, value):
        data = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        origin = self.headers.get("Origin", "")
        if origin.startswith("chrome-extension://"):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_OPTIONS(self):
        origin = self.headers.get("Origin", "")
        if not origin.startswith("chrome-extension://"):
            return self.send_json(403, {"ok": False, "error": "Unexpected origin"})
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Local-Token")
        self.send_header("Access-Control-Max-Age", "600")
        if self.headers.get("Access-Control-Request-Private-Network") == "true":
            self.send_header("Access-Control-Allow-Private-Network", "true")
        self.end_headers()

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/health":
            return self.send_json(200, {"ok": True, "version": "2.3"})
        if path == "/diagnostics":
            con = connect_db()
            conv_count = con.execute("SELECT COUNT(*) n FROM conversations").fetchone()["n"]
            msg_count = con.execute("SELECT COUNT(*) n FROM messages").fetchone()["n"]
            con.close()
            return self.send_json(200, {
                "ok": True, "version": "2.3",
                "conversations": conv_count, "messages": msg_count,
                "output_dir": str(OUTPUT_DIR)
            })
        return self.send_json(404, {"ok": False, "error": "Not found"})

    def do_POST(self):
        if urlparse(self.path).path != "/ingest_round":
            return self.send_json(404, {"ok": False, "error": "Not found"})
        origin = self.headers.get("Origin", "")
        if origin and not origin.startswith("chrome-extension://"):
            return self.send_json(403, {"ok": False, "error": "Unexpected origin"})
        if self.headers.get("X-Local-Token", "") != TOKEN:
            return self.send_json(401, {"ok": False, "error": "Invalid local token"})

        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_BODY:
            return self.send_json(413, {"ok": False, "error": "Body missing or too large"})

        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            item = normalize_payload(payload)
        except Exception as exc:
            return self.send_json(400, {"ok": False, "error": f"Invalid payload: {exc}"})

        now = utc_now()
        RAW_DIR.mkdir(parents=True, exist_ok=True)
        con = connect_db()
        try:
            existing_conv = con.execute(
                "SELECT conversation_id FROM conversations WHERE conversation_id=?",
                (item["conversation_id"],)
            ).fetchone()

            if existing_conv:
                con.execute("""
                    UPDATE conversations SET title=?, url=?, last_seen_utc=?
                    WHERE conversation_id=?
                """, (item["title"], item["url"], now, item["conversation_id"]))
            else:
                con.execute("""
                    INSERT INTO conversations
                    (conversation_id,title,url,first_seen_utc,last_seen_utc)
                    VALUES (?,?,?,?,?)
                """, (item["conversation_id"], item["title"], item["url"], now, now))

            inserted = updated = unchanged = 0
            for msg in item["messages"]:
                key = message_key(msg)
                row = con.execute("""
                    SELECT id, text, ordinal, message_id FROM messages
                    WHERE conversation_id=? AND message_key=?
                """, (item["conversation_id"], key)).fetchone()

                if row is None:
                    con.execute("""
                        INSERT INTO messages
                        (conversation_id,message_key,message_id,role,text,ordinal,captured_at_utc,updated_at_utc)
                        VALUES (?,?,?,?,?,?,?,?)
                    """, (
                        item["conversation_id"], key, msg["message_id"], msg["role"],
                        msg["text"], msg["ordinal"], now, now
                    ))
                    inserted += 1
                elif row["text"] != msg["text"] or row["ordinal"] != msg["ordinal"]:
                    con.execute("""
                        UPDATE messages
                        SET text=?, ordinal=?, updated_at_utc=?,
                            message_id=CASE WHEN ?='' THEN message_id ELSE ? END
                        WHERE id=?
                    """, (
                        msg["text"], msg["ordinal"], now,
                        msg["message_id"], msg["message_id"], row["id"]
                    ))
                    updated += 1
                else:
                    unchanged += 1

            con.commit()

            # Save exact received snapshot for audit/recovery.
            raw = {
                **item,
                "received_at_utc": now,
                "received_message_count": len(item["messages"])
            }
            raw_text = json.dumps(raw, ensure_ascii=False, indent=2)
            raw_name = safe_name(item["conversation_id"][:32]) + "_" + now.replace(":", "-") + ".json"
            raw_path = RAW_DIR / raw_name
            raw_path.write_text(raw_text, encoding="utf-8")

            markdown_path = rebuild_markdown(con, item["conversation_id"])
            total = con.execute(
                "SELECT COUNT(*) n FROM messages WHERE conversation_id=?",
                (item["conversation_id"],)
            ).fetchone()["n"]
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

        status = "new" if not existing_conv else ("updated" if inserted or updated else "unchanged")
        print(
            f"[SAVE] v2.3 conversation={item['conversation_id']} "
            f"received={len(item['messages'])} inserted={inserted} "
            f"updated={updated} unchanged={unchanged} total={total} "
            f"markdown={markdown_path}",
            flush=True
        )
        return self.send_json(200, {
            "ok": True,
            "status": status,
            "conversation_id": item["conversation_id"],
            "title": item["title"],
            "received": len(item["messages"]),
            "inserted": inserted,
            "updated": updated,
            "unchanged": unchanged,
            "total_messages": total,
            "markdown": str(markdown_path),
            "raw_snapshot": str(raw_path)
        })


if __name__ == "__main__":
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    con = connect_db()
    con.close()
    print("=" * 60)
    print("ChatGPT Web Sync V2.3 - full transcript snapshot per completed turn")
    print(f"Listening: http://{HOST}:{PORT}")
    print(f"Markdown:  {OUTPUT_DIR}")
    print(f"Database:  {DB_PATH}")
    print(f"Token:     {TOKEN}")
    print("Keep this window open. Ctrl+C to stop.")
    print("=" * 60, flush=True)
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
