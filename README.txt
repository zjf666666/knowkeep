# ChatGPT Web Sync V2.3

This release focuses ONLY on complete ChatGPT web conversation capture.

## Main behavior
- It does not wait for the next user message.
- When the latest assistant message becomes stable and generation controls are absent, it sends the entire currently-rendered transcript snapshot.
- The Python service upserts all messages and rebuilds one Markdown file for the conversation.
- Later snapshots update the same message by Message ID; where no ID is exposed, role + transcript ordinal is used as a fallback.
- A raw JSON snapshot is retained for each successful ingest.

## Install
1. Stop the current Python server with Ctrl+C.
2. Back up your current project folder, especially `data/`, `obsidian_output/`, `local_token.txt`, `config.js`.
3. Replace the extension `content.js` with `chrome_extension/content.js`.
4. Replace project-root `server.py` with `server.py`.
5. Keep the existing `manifest.json`, `background.js`, and `config.js` if your token is already configured. The copies in this package are included for reference.
6. Start `python server.py` from your project root.
7. Open `chrome://extensions` and reload the extension.
8. Reload every open ChatGPT tab with Ctrl+R.
9. Verify `http://127.0.0.1:8765/health` returns version 2.3.

## Test
Create a new ChatGPT conversation and send three separate questions. Wait for each answer to finish. After EACH answer, a Markdown file should be created/updated immediately; do not send the next question to trigger it.

Expected browser logs:
- [V2.3] ASSISTANT_TURN_COMPLETE
- [V2.3] SEND_STARTED
- [V2.3] SEND_SUCCESS

Expected Python log:
- [SAVE] v2.3 ... received=... inserted=... updated=...

## Important
- Do not delete the existing SQLite database. The schema is compatible with the prior V2.x `messages` and `conversations` tables.
- This is DOM-based capture, not an official ChatGPT API. ChatGPT can change its page structure. It captures the currently rendered message list; if ChatGPT virtualizes or has not loaded older messages into the DOM, the snapshot may not include those not-rendered messages.
- The package has syntax-checked JavaScript and Python, but needs your Chrome end-to-end test.
