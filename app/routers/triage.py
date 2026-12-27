from time import perf_counter

from fastapi import APIRouter, HTTPException

from app.claims import check_claim, check_text
from app.database import SessionDep
from app.dependencies import StoreDep
from app.facts import (
    category_trend_facts, item_facts, model_facts, shop_history_facts, signal_facts,
)
from app.listing import listing_note, listing_points
from app.llm import LLMDep
from app.models import InteractionLog
from app.prompts import build_triage_prompt
from app.schemas import TriageDraft, TriageResponse
from app.signals import compute_signals, explain_review, past_hit_rates

router = APIRouter(tags=["triage"])


def note_on_reasons(baseline: dict) -> str | None:
    """The official data lists only 3 factors. Say so when none of them explains the verdict."""
    reasons = baseline["top3_reasons"]
    if baseline["verdict"] == "驳回" and "贡献-" not in reasons:
        return "以上都是加分项，但分数仍不到 0.5。现有数据看不出是什么拉低了分数。"
    if baseline["verdict"] == "放行" and "贡献+" not in reasons:
        return "以上都是减分项，但分数仍达到 0.5。现有数据看不出是什么推高了分数。"
    return None


# POST, not GET: every call costs money and saves a row.
@router.post("/items/{item_id}/triage", response_model=TriageResponse)
def triage_item(item_id: str, store: StoreDep, llm: LLMDep, session: SessionDep):
    if item_id not in store.items or item_id not in store.scores:
        raise HTTPException(status_code=404, detail="找不到这件商品")

    facts = [
        *model_facts(item_id, store),
        *signal_facts(item_id, store),
        shop_history_facts(item_id, store)[-1],  # older rows made the LLM quote outdated counts
        *category_trend_facts(item_id, store),
        *item_facts(item_id, store),
    ]
    started = perf_counter()
    draft = llm.generate_json(build_triage_prompt(facts), TriageDraft)
    seconds = round(perf_counter() - started, 2)

    known = {f.ref: f for f in facts}
    baseline = store.scores[item_id]
    item = store.items[item_id]
    signals = compute_signals(item, baseline["verdict"], store)
    response = TriageResponse(
        item_id=item_id,
        machine_verdict=baseline["verdict"],
        baseline_score=float(baseline["score"]),
        signals=signals,
        summary=check_text(draft.summary, facts),
        reasons=[check_claim(c, known) for c in draft.reasons],
        background=[check_claim(c, known) for c in draft.background],
        reasons_note=note_on_reasons(baseline),
        review_note=explain_review(signals, baseline["verdict"], past_hit_rates(store, item["listing_batch"])),
        listing_points=listing_points(item["attr_vals"]),
        listing_note=listing_note(item["attr_vals"]),
    )
    session.add(InteractionLog(
        item_id=item_id, kind="explain", answer=response.model_dump(mode="json"),
        facts=[f.model_dump(mode="json") for f in facts], llm_model=llm.model, seconds=seconds,
    ))
    session.commit()
    return response
