from datetime import datetime, timezone
from typing import Literal

from pydantic import model_validator
from sqlmodel import JSON, AutoString, Field, SQLModel


class OverrideBase(SQLModel):
    human_verdict: Literal["放行", "驳回"] = Field(sa_type=AutoString)
    reason_code: str | None = None
    note: str = Field(min_length=1)
    operator: str = Field(min_length=1)


class OverrideCreate(OverrideBase):
    """运营提交推翻时发来的内容。"""

    @model_validator(mode="after")
    def reject_needs_reason_code(self):
        if self.human_verdict == "驳回" and not self.reason_code:
            raise ValueError("改判驳回时必须填写理由码 R01–R12")
        return self


class Override(OverrideBase, table=True):
    """数据库里的一条推翻记录（只增不改，用于审计）。"""

    id: int | None = Field(default=None, primary_key=True)
    item_id: str = Field(index=True)
    machine_verdict: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class TeamNoteCreate(SQLModel):
    text: str = Field(min_length=1, max_length=200)
    author: str = Field(min_length=1)
    applies_to: Literal["attribute", "category", "shop", "all"] = Field(sa_type=AutoString)
    value: str = ""  # the attribute word, category or shop; empty for "all"


class TeamNoteRetire(SQLModel):
    retired_by: str = Field(min_length=1)


class TeamNote(TeamNoteCreate, table=True):
    """One note in the shared team memory. Never deleted or edited, only retired."""

    id: int | None = Field(default=None, primary_key=True)
    item_id: str  # the item it was written on
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    retired_at: datetime | None = None
    retired_by: str | None = None


class EvidenceLog(SQLModel, table=True):
    """One row per web search: what was asked, what came back, and where from.
    No row = the information doesn't count."""

    id: int | None = Field(default=None, primary_key=True)
    item_id: str = Field(index=True)
    question: str
    query: str
    result_text: str
    sources: list[dict] = Field(default_factory=list, sa_type=JSON)
    fetched_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class InteractionLog(SQLModel, table=True):
    """One row per Explain or Chat: what was asked, what the LLM saw and what it answered."""

    id: int | None = Field(default=None, primary_key=True)
    item_id: str = Field(index=True)
    kind: str  # "explain" | "chat" | "web" (a web search added to a chat)
    question: str | None = None
    answer: dict = Field(sa_type=JSON)  # the full API response, with claims and check results
    facts: list[dict] = Field(sa_type=JSON)  # internal data the LLM saw
    evidence_ids: list[int] = Field(default_factory=list, sa_type=JSON)  # web pages: see EvidenceLog
    llm_model: str
    seconds: float
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
