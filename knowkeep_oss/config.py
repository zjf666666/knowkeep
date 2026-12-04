from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VAULT = Path.home() / "Documents" / "Obsidian Vault"
DB_PATH = ROOT / "data" / "conversations_v2.sqlite3"
STATE_PATH = ROOT / "knowkeep_oss" / "state" / "oss_capture_state.json"
EXCLUDED_WORKSPACES = {"chatgpt_web_sync_v2", "knowkeep"}
PROJECT_ALIASES = {
    "个人知识沉淀": ("个人知识沉淀", "知识采集", "会话自分析", "知识分类"),
    "ai-workflow": ("engineering-workflow", "ai-workflow", "工程工作流", "itc 验收", "itc_readiness"),
    "DLP终端": ("dlp-endpoint", "rjepagent", "rjepmonitor", "usb只读", "dlp 终端", "dlp终端", "base64urlcodec", "feature-2026-11-23t17-08-12-303"),
    "feishu_knowledge_bot": ("飞书知识机器人", "飞书知识库机器人", "飞书知识库问答机器人", "feishu-kb-bot", "ai-productivity"),
}
PROJECT_GIT_REPOS = {
    "个人知识沉淀": {"repos": ("knowkeep", "chatgpt_web_sync_v2")},
    "AI工作流引擎": {"repos": ("ai-workflow", "engineering-workflow")},
    "DLP终端": {"repos": ("dlp-endpoint",)},
    "feishu_knowledge_bot": {"repos": ("feishu-kb-bot", "ai-productivity", "feishu_knowledge_bot"), "context": "飞书机器人"},
    "hyperscan": {"repos": ("hyperscan",)},
    "Hyperscan学习": {"repos": ("Hyperscan学习",)},
}
DEPENDENCIES = {
    "pydantic": "pydantic",
    "frontmatter": "python-frontmatter",
    "markdown_it": "markdown-it-py",
    "rapidfuzz": "rapidfuzz",
    "rank_bm25": "rank-bm25",
}
