from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.models import TeamNote
from app.signals import RiskSignals


class Item(BaseModel):
    """上架当天就能看到的商品信息（不含真实档位 tier）。"""

    item_id: str
    attr_vals: str
    cate_code: str
    cate_group: str
    shop_id: str
    supplier_id: str
    supplier_region: str
    fulfillment_mode: str
    price: float | None
    has_price_ref: int
    n_attr_rows: int
    n_attr_types: int
    is_complete: int
    listing_batch: str
    score_band: str
    onsale_band: str
    follow_band: str
    is_old_shop: int
    is_fashion_shop: int
    is_quality_shop: int
    is_potential_shop: int
    is_kol_shop: int
    is_mid_price_shop: int
    shop_level: str
    shop_main_cate: str
    supplier_layer: str

    @field_validator("price", mode="before")
    @classmethod
    def empty_price_is_none(cls, v):
        return None if v == "" else v


class BaselineScore(BaseModel):
    score: float
    verdict: str
    top3_reasons: str


class ItemDetail(BaseModel):
    item: Item
    baseline: BaselineScore | None


class Fact(BaseModel):
    """One piece of evidence. The LLM cites `ref`; everything else comes from our code."""

    ref: str
    label: str
    value: str
    source: str
    url: str | None = None
    published_at: str | None = None
    date_note: str | None = None  # web pages: why the date may be wrong
    authority: int | None = None  # web pages: 0–4, 3 and above is highly authoritative


class CitationDraft(BaseModel):
    ref: str
    quote: str = ""  # web pages only: exact words copied from the page


class ClaimDraft(BaseModel):
    """What the LLM writes: one statement plus the refs that support it."""

    text: str
    citations: list[CitationDraft] = []
    section: str = ""  # chat only: the heading this point belongs under


class Citation(Fact):
    quote: str | None = None


class Claim(BaseModel):
    """A ClaimDraft after our code has checked it (app/claims.py)."""

    text: str
    citations: list[Citation]
    section: str = ""
    status: Literal["checked", "inference", "problem", "no_evidence"]
    problems: list[str]
    verified: list[str] = []  # the exact words and numbers that code found in the source


class TriageDraft(BaseModel):
    """LLM only produces this: an explanation. Review flags come from code (app/signals.py)."""

    summary: str
    reasons: list[ClaimDraft]
    background: list[ClaimDraft]


class TriageResponse(BaseModel):
    item_id: str
    machine_verdict: str
    baseline_score: float
    signals: RiskSignals
    summary: Claim
    reasons: list[Claim]
    background: list[Claim]
    reasons_note: str | None  # written by code
    review_note: str  # written by code
    listing_points: list[str]  # written by code
    listing_note: str  # written by code


class ItemNotes(BaseModel):
    notes: list[TeamNote]  # most specific first
    retired: list[TeamNote]
    ai_limit: int  # the LLM only gets the first few
    scopes: list[dict]  # what a new note can apply to, and how many items that covers


class ChatRequest(BaseModel):
    message: str = Field(min_length=1)
    previous_id: int | None = None  # the saved answer that this question follows


class ChatResponse(BaseModel):
    item_id: str
    answer: str
    claims: list[Claim]
    tool_calls: list[str]
    evidence_ids: list[int]
    warnings: list[str] = []  # written by code: what failed while answering
    notes: list[Fact] = []  # team memory that the LLM was given
    notes_left_out: int = 0
    previous_id: int | None = None  # the answer before this one in the same conversation
    based_on: int | None = None  # web round only: the saved answer that it adds to
    unused_recalls: list[dict] = []  # web round only: recall pages that the answer didn't use
