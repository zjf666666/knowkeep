from enum import Enum
import re
from typing import List, Optional
from pydantic import BaseModel, Field, field_validator, model_validator
from .config import PROJECT_ALIASES


class MemoryAction(str, Enum):
    ADD = "ADD"
    UPDATE = "UPDATE"
    NOOP = "NOOP"


def canonical_project(value: Optional[str]) -> Optional[str]:
    if not value:
        return value
    norm = value.casefold().replace(" ", "")
    for canonical, aliases in PROJECT_ALIASES.items():
        if any(alias.casefold().replace(" ", "") in norm or norm in alias.casefold().replace(" ", "") for alias in (canonical, *aliases)):
            return canonical
    return value.strip(" []")


def semantic_slug(title: str) -> str:
    low=title.casefold()
    choices=(
        (("subprocess", "gbk"), "Windows subprocess GBK 解码问题"),
        (("openlocalmachinegpo", "0x800703ee"), "OpenLocalMachineGPO 0x800703EE 环境故障"),
        (("pi_rules.md", "会话"), "pi_rules.md 重载与会话清理"),
        (("antigravity", "cli"), "Antigravity CLI 本机接入机制"),
        (("代理环境变量", "引号"), "cmd 代理变量引号问题"),
        (("429", "重试"), "LLM 429 重试机制"),
        (("base64urlcodec",), "Base64UrlCodec 工作流端到端交付"),
        (("usb", "只读"), "USB 只读策略通道拆分与排障"),
        (("feishu", "429"), "feishu_knowledge_bot 429 重试修复"),
        (("run 级互斥锁",), "工作流 run 级互斥锁机制"),
        (("交付", "决策"), "文档交付决策准入机制"),
        (("文件锁", "核验"), "Windows exe 占用与核验"),
    )
    for markers,short in choices:
        if all(x in low for x in markers): return short
    phrase=re.split(r"[，,；;：:。！？!?\n]",title,maxsplit=1)[0].strip()
    return phrase or title.strip()


class Evidence(BaseModel):
    message_id: str
    timestamp: Optional[str] = None
    quote: str = ""
    role: str = "user"


class MemoryItem(BaseModel):
    kind: str
    title: str
    body: str = ""
    slug_title: Optional[str] = None
    description: str = ""
    final_solution: str = ""
    rejected_solutions: str = "未见否决记录"
    progress: str = ""
    source_summary: str = ""
    question: str = ""
    answer: str = ""
    topic: str = ""
    preference: str = ""
    scope: str = ""
    uncertainty: str = ""
    proposed_at: str = ""
    decided_at: str = "暂未定稿"
    progress_at: str = ""
    evidence_period: str = "时间未知"
    delivery_status: str = ""
    ai_context: str = ""
    project: Optional[str] = None
    evidence: List[Evidence] = Field(default_factory=list)
    action: MemoryAction = MemoryAction.ADD
    generalization_proof: Optional[str] = None
    comparison_decision: Optional[str] = None
    comparison_reason: Optional[str] = None
    needs_project_review: bool = False
    candidate_projects: List[str] = Field(default_factory=list)
    related_note_paths: List[str] = Field(default_factory=list)
    target_note: Optional[str] = None
    origins: List[str] = Field(default_factory=list)
    session_ids: List[str] = Field(default_factory=list)

    @field_validator("project", mode="before")
    @classmethod
    def normalize_project(cls, value):
        return canonical_project(value)

    @field_validator("kind")
    @classmethod
    def valid_kind(cls, value):
        if value not in {"project", "knowledge", "preference", "project_context"}:
            raise ValueError("kind must be project, knowledge, preference, or project_context")
        return value

    @model_validator(mode="after")
    def require_preference_proof(self):
        text=(self.title+" "+self.body).casefold()
        feishu_markers=("feishu_knowledge_bot","feishu-kb-bot","飞书知识机器人","飞书知识库问答机器人")
        if any(marker.casefold() in text for marker in feishu_markers):
            self.project="feishu_knowledge_bot"
        if self.kind == "preference" and not self.generalization_proof:
            raise ValueError("preference requires generalization_proof")
        if (not self.slug_title or re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)+", self.slug_title.casefold())
                or len(self.slug_title)>48):
            # Prefer a topic-sized phrase; never cut through a word or Han phrase.
            self.slug_title = semantic_slug(self.title)
        if self.kind == "project":
            self.description = self.description or self.body
            self.progress = self.progress or self.body
        elif self.kind == "project_context":
            self.project = self.project or self.title
            self.description = self.description or self.body
        elif self.kind == "knowledge":
            self.question = self.question or self.title
            self.answer = self.answer or self.body
        else:
            self.project = None
            self.topic = self.topic or self.title
            self.preference = self.preference or self.body or self.topic
            self.scope = self.scope or "通用；适用于用户明确提出长期协作规则的场景。"
            self.uncertainty = self.uncertainty or self.generalization_proof or "长期性由明确规则表述支持。"
        return self


class Session(BaseModel):
    session_id: str
    title: str
    origin: str
    cwd: str = ""
    messages: List[Evidence]

    @field_validator("origin")
    @classmethod
    def valid_origin(cls, value):
        if value not in {"Pi", "Codex", "Markdown", "Antigravity"}:
            raise ValueError("unsupported origin")
        return value
