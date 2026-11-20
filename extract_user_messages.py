# -*- coding: utf-8 -*-
"""从 pi 会话历史提取用户消息语料（新->旧），用于对话偏好分析"""
import os, json, re, sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
SESSIONS = str(Path.home() / '.pi/agent/sessions')
ARCHIVED = str(Path.home() / '.pi-web/archived-sessions')
OUT = str(Path(__file__).resolve().parent / 'user_messages_corpus.txt')
MAX_MSG = 600          # 每条消息最多保留字符
MIN_MSG = 2            # 忽略过短消息

files = []
for root, dirs, fs in os.walk(SESSIONS):
    for f in fs:
        if f.endswith(".jsonl"):
            files.append(os.path.join(root, f))
for f in os.listdir(ARCHIVED) if os.path.isdir(ARCHIVED) else []:
    if f.endswith(".jsonl"):
        files.append(os.path.join(ARCHIVED, f))

# 文件名前缀即启动时间，倒序 = 从新到旧
files.sort(key=lambda p: os.path.basename(p), reverse=True)

def extract_text(content):
    if isinstance(content, str):
        return content
    parts = []
    if isinstance(content, list):
        for c in content:
            if isinstance(c, dict) and c.get("type") == "text":
                parts.append(c.get("text", ""))
    return "\n".join(parts)

total_msgs, total_chars = 0, 0
with open(OUT, "w", encoding="utf-8") as out:
    for fp in files:
        # 跳过当前正在写的本会话（今天 07:58 的 Desktop 会话）
        if "2026-11-12T07-58-02" in fp:
            continue
        rel = os.path.relpath(fp, SESSIONS) if fp.startswith(SESSIONS) else "archived/" + os.path.basename(fp)
        msgs = []
        try:
            with open(fp, encoding="utf-8", errors="replace") as f:
                for line in f:
                    try:
                        rec = json.loads(line)
                    except Exception:
                        continue
                    if rec.get("type") != "message":
                        continue
                    m = rec.get("message", {})
                    if m.get("role") != "user":
                        continue
                    ts = rec.get("timestamp", "")
                    text = extract_text(m.get("content")).strip()
                    if not text:
                        continue
                    # 过滤明显的系统注入内容
                    if text.startswith("<") and len(text) > 2000 and "system" in text[:100].lower():
                        continue
                    if len(text) > MAX_MSG:
                        text = text[:MAX_MSG] + "…[截断]"
                    if len(text) >= MIN_MSG:
                        msgs.append((ts, text.replace("\n", " ⏎ ")))
        except Exception as e:
            print(f"ERR {fp}: {e}")
            continue
        if not msgs:
            continue
        out.write(f"\n===== 会话 {os.path.basename(fp)} | {rel} | {len(msgs)} 条用户消息 =====\n")
        for ts, text in msgs:
            out.write(f"[{ts}] {text}\n")
            total_msgs += 1
            total_chars += len(text)

print(f"会话文件总数: {len(files)}")
print(f"提取用户消息: {total_msgs} 条, 共 {total_chars} 字符")
print(f"输出: {OUT} ({os.path.getsize(OUT)} bytes)")
