import json
import logging
import queue
import re
from dataclasses import replace
from functools import wraps
from time import perf_counter
from typing import Callable

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from sqlmodel import Session, select

from app.claims import check_claim
from app.database import SessionDep
from app.dependencies import DataStore, StoreDep
from app.llm import LLMClient, LLMDep, LLMError, Tool, in_background
from app.models import EvidenceLog, InteractionLog
from app.memory import MAX_NOTES, note_fact, related_notes
from app.prompts import CHAT_SKILLS, CHAT_SYSTEM, WEB_SKILLS, WEB_SYSTEM, build_notes, build_web_question
from app.facts import item_facts
from app.schemas import ChatRequest, ChatResponse, Claim, ClaimDraft, Fact
from app.skills import load_skill_tool
from app.subagents import web_research_subagent_tool
from app.tools import (
    RECALLS, item_data_tools, save_supported_claims, saved_evidence_tool,
    submit_answer_tool,
)

router = APIRouter(tags=["chat"])
logger = logging.getLogger(__name__)

MIN_RECENT_TURNS = 2  # always keep at least this many recent turns verbatim
COMPACT_BATCH_SIZE = 3  # fold older turns in fixed batches so the prefix stays KV-cacheable between compactions


RECALL_TITLE = re.compile(r"recall|warn|safety alert|召回|警报|警示", re.I)


def failure_warnings(failed_tools: list[str], logs: list[EvidenceLog]) -> list[str]:
    """Written by code, so the LLM can't forget to mention a failure."""
    warnings = []
    if "search_web" in failed_tools:
        if any(log.sources for log in logs):
            warnings.append("One web search failed. Outside information may be incomplete.")
        else:
            warnings.append("Web search failed. This answer uses our own data only.")
    if any(name != "search_web" for name in failed_tools):
        warnings.append("Some of our own data could not be read. This answer may be incomplete.")
    return warnings


STEP_NAMES = {
    "get_item_fields": "Read the product details",
    "get_model_verdict": "Read the 爆品模型 verdict",
    "get_shop_history": "Read the shop history",
    "get_category_trend": "Read the category demand",
    "get_risk_signals": "Check the review rule and the listing",
    "get_evidence_strength": "Compare with similar past items",
    "get_other_item": "Read the other item",
    "get_reason_codes": "Read the reason codes",
    "get_saved_web_evidence": "Check team's saved web evidence",
    "delegate_web_research": "Delegate web research to isolated subagent",
}


def unused_recalls(claims: list[Claim], logs: list[EvidenceLog]) -> list[dict]:
    """Recall pages that were found but not used, so 运营 can still open them."""
    used = {c.url for claim in claims for c in claim.citations}
    pages = {p["uri"]: p for log in logs for p in log.sources
             if RECALL_TITLE.search(p["title"]) and p["uri"] not in used}
    return [{k: p[k] for k in ("title", "uri", "published_at", "date_note", "authority")} for p in pages.values()]


def with_steps(tool: Tool, send: Callable[[dict], None]) -> Tool:
    """Tell the page when a tool starts and ends."""
    if tool.final:
        return tool

    @wraps(tool.run)
    def run(**args):
        if tool.name == "search_web":
            name = f'Search the web: "{args.get("query")}"'
        elif tool.name == "load_skill":
            name = f'Load skill: "{args.get("name")}"'
        else:
            name = STEP_NAMES[tool.name]
        send({"type": "step", "text": name, "state": "running"})
        try:
            output = tool.run(**args)
        except Exception:
            send({"type": "step", "text": name, "state": "failed"})
            raise
        if "pages" in output:
            name += f" (pages found: {len(output['pages'])})"
        send({"type": "step", "text": name, "state": "skipped" if "error" in output else "done"})
        return output

    return replace(tool, run=run)


@router.post("/items/{item_id}/chat")
def chat_about_item(
    item_id: str, body: ChatRequest, store: StoreDep, llm: LLMDep, session: SessionDep
) -> StreamingResponse:
    """Answers from our own data only; it never searches the web.
    Streams one JSON object per line: "step" while it works, then one "answer"
    (a ChatResponse) or one "error". Only steps are live: the answer is sent after code checked it."""
    if item_id not in store.items or item_id not in store.scores:
        raise HTTPException(status_code=404, detail="找不到这件商品")
    if body.previous_id is not None:
        previous = session.get(InteractionLog, body.previous_id)
        if previous is None or previous.item_id != item_id or previous.kind != "chat":
            raise HTTPException(status_code=404, detail="找不到之前的回答")
    return stream(session, lambda own_session, send: answer_question(
        item_id, body.message, None, body.previous_id, store, llm, own_session, send))


@router.post("/items/{item_id}/chat/{chat_id}/web")
def add_web_search(
    item_id: str, chat_id: int, store: StoreDep, llm: LLMDep, session: SessionDep
) -> StreamingResponse:
    """Only when 运营 asks for it: search the web and add to a saved answer. Streams like /chat."""
    first = session.get(InteractionLog, chat_id)
    if first is None or first.item_id != item_id or first.kind != "chat":
        raise HTTPException(status_code=404, detail="找不到这条回答")
    if not store.items[item_id]["attr_vals"]:
        raise HTTPException(status_code=400, detail="没有商品属性，不知道是什么商品，无法联网搜索")
    return stream(session, lambda own_session, send: answer_question(
        item_id, first.question, first, first.answer.get("previous_id"), store, llm, own_session, send))


def stream(session: Session, answer: Callable[[Session, Callable], InteractionLog]) -> StreamingResponse:
    events = queue.Queue()
    engine = session.get_bind()  # the work runs in its own thread, so it needs its own session

    def work():
        try:
            with Session(engine) as own_session:
                saved = answer(own_session, events.put)
                events.put({"type": "answer", "id": saved.id, "data": saved.answer})
        except LLMError as e:
            events.put({"type": "error", "detail": str(e)})
        except Exception:
            logger.exception("Chat failed")
            events.put({"type": "error", "detail": "Something went wrong. Please try again later."})

    def lines():
        in_background(work)
        while True:
            event = events.get()
            yield json.dumps(event, ensure_ascii=False) + "\n"
            if event["type"] != "step":
                return

    return StreamingResponse(lines(), media_type="application/x-ndjson")


def _turn_conclusion(answer: dict) -> str:
    """Deterministic digest of one saved turn: reuse the structured '结论' claim (<= 40 chars)."""
    claims = answer.get("claims") or []
    for claim in claims:
        if claim.get("section") == "结论" and claim.get("text"):
            return claim["text"]
    if claims and claims[0].get("text"):
        return claims[0]["text"]
    first_line = (answer.get("answer") or "").splitlines()[0:1]
    return first_line[0][:80] if first_line else ""


def _register_web_quotes(web: InteractionLog, known: dict[str, Fact]) -> list[str]:
    """Add quoted web citations from a prior web round into `known`, and return excerpt lines."""
    lines: list[str] = []
    for claim in web.answer.get("claims") or []:
        for c in claim.get("citations") or []:
            if c.get("url") and c.get("quote"):
                known[c["ref"]] = Fact(**{**c, "value": c["quote"]})
                lines.append(f"  网页 {c['ref']}（{c['label']}）原文：{c['quote']}")
    return lines


def derive_thread_messages(
    item_id: str, previous_id: int | None, session: Session, known: dict[str, Fact],
) -> list[dict]:
    """Project this thread's append-only InteractionLog chain into true multi-turn LLM messages.
    - While short (< MIN_RECENT_TURNS + COMPACT_BATCH_SIZE prior turns): append-only verbatim pairs
      so every follow-up reuses the entire prior prefix in DeepSeek's KV cache.
    - When long: deterministically fold older turns in fixed batches (COMPACT_BATCH_SIZE) into one
      compact digest using each turn's structured '结论' claim, without extra LLM calls."""
    chain: list[InteractionLog] = []
    seen_ids: set[int] = set()
    cursor = previous_id
    while cursor is not None and cursor not in seen_ids:
        seen_ids.add(cursor)
        chat = session.get(InteractionLog, cursor)
        if chat is None:
            break
        chain.append(chat)
        cursor = chat.answer.get("previous_id")
    if not chain:
        return []
    chain.reverse()  # oldest first

    web_by_chat: dict[int, list[InteractionLog]] = {}
    web_rounds = session.exec(select(InteractionLog).where(
        InteractionLog.item_id == item_id, InteractionLog.kind == "web"
    )).all()
    for web in web_rounds:
        base_id = web.answer.get("based_on")
        if base_id is not None:
            web_by_chat.setdefault(base_id, []).append(web)

    item_header = f"当前讨论的商品：{item_id}\n\n"
    compacted_count = (
        ((len(chain) - MIN_RECENT_TURNS) // COMPACT_BATCH_SIZE) * COMPACT_BATCH_SIZE
        if len(chain) >= MIN_RECENT_TURNS + COMPACT_BATCH_SIZE
        else 0
    )

    messages: list[dict] = []
    if compacted_count > 0:
        digest_lines = [f"[早期对话摘要（第 1–{compacted_count} 轮）]"]
        for idx, chat in enumerate(chain[:compacted_count], start=1):
            line = f"- 轮 {idx} 问：{chat.question} → 结论：{_turn_conclusion(chat.answer)}"
            for web in web_by_chat.get(chat.id, []):
                _register_web_quotes(web, known)
                web_conclusion = _turn_conclusion(web.answer)
                if web_conclusion:
                    line += f"；联网补充：{web_conclusion}"
            digest_lines.append(line)
        messages.append({"role": "user", "content": item_header + "\n".join(digest_lines)})
        messages.append({"role": "assistant", "content": "已了解以上早期对话结论。"})

    for idx, chat in enumerate(chain[compacted_count:]):
        user_text = (item_header if compacted_count == 0 and idx == 0 else "") + (chat.question or "")
        assistant_parts = [chat.answer.get("answer", "")]
        for web in web_by_chat.get(chat.id, []):
            assistant_parts.append(f"选品助手联网后补充：{web.answer.get('answer', '')}")
            assistant_parts.extend(_register_web_quotes(web, known))
        messages.append({"role": "user", "content": user_text})
        messages.append({"role": "assistant", "content": "\n".join(assistant_parts)})
    return messages


def answer_question(
    item_id: str, question: str, first: InteractionLog | None, previous_id: int | None,
    store: DataStore, llm: LLMClient, session: Session, send: Callable[[dict], None],
) -> InteractionLog:
    """`first` is None: answer from our own data. Otherwise: search the web and add to that answer."""
    known: dict[str, Fact] = {}  # facts the agent has looked up: the only ones it may cite
    history = derive_thread_messages(item_id, previous_id, session, known)
    logs: list[EvidenceLog] = []
    reused_logs: list[EvidenceLog] = []
    topics: set[str] = set()
    sub_failed_tools: list[str] = []
    drafts: list[ClaimDraft] = []
    skill_names = WEB_SKILLS if first else CHAT_SKILLS
    tools = [
        *item_data_tools(item_id, store, known),
        saved_evidence_tool(item_id, session, known, reused_logs, topics),
        load_skill_tool(skill_names),
        submit_answer_tool(drafts),
    ]
    active = [n for n in related_notes(store.items[item_id], store, session) if n.retired_at is None]
    notes = [note_fact(n) for n in active[:MAX_NOTES]]
    known.update({n.ref: n for n in notes})
    if notes:
        send({"type": "step", "text": f"Read team memory (notes: {len(notes)})", "state": "done"})
    system, prompt = CHAT_SYSTEM, question
    if first:
        attributes = next(f for f in item_facts(item_id, store) if f.ref == "item.attr_vals")
        known.update({f.ref: f for f in [attributes, *(Fact(**f) for f in first.facts if f["source"] != "team memory")]})
        tools.append(web_research_subagent_tool(
            store.items[item_id], question, llm, session, known, logs, reused_logs,
            topics, sub_failed_tools, send,
        ))
        system, prompt = WEB_SYSTEM, build_web_question(
            question, first.answer["answer"], [f for f in known.values() if f.url is None and f.source != "team memory"])
    if not history:
        prompt = f"当前讨论的商品：{item_id}\n\n" + prompt
    notes_block = build_notes(notes)
    if notes_block:
        prompt = f"{prompt}\n\n{notes_block.strip()}"
    started = perf_counter()
    result = llm.run_agent(
        system=system, question=prompt, tools=[with_steps(t, send) for t in tools], history=history,
    )
    seconds = round(perf_counter() - started, 2)

    if drafts and all(d.section != "结论" for d in drafts):
        drafts[0].section = "结论"  # the first point answers the question, but the LLM sometimes mislabels it
    claims = [check_claim(d, known) for d in drafts]
    save_supported_claims(claims, logs, session)
    warnings = failure_warnings([*result.failed_tools, *sub_failed_tools], logs)
    if first and not warnings and RECALLS not in topics:
        warnings.append("Recalls were not searched this time.")
    all_evidence_logs = [*logs, *reused_logs]
    response = ChatResponse(
        item_id=item_id,
        answer="\n".join(c.text for c in claims) or result.answer,
        claims=claims,
        tool_calls=result.tool_calls,
        evidence_ids=list(dict.fromkeys(log.id for log in all_evidence_logs if log.id is not None)),
        warnings=warnings,
        notes=notes,
        notes_left_out=len(active) - len(notes),
        previous_id=previous_id,
        based_on=first.id if first else None,
        unused_recalls=unused_recalls(claims, all_evidence_logs),
    )
    saved = InteractionLog(
        item_id=item_id, kind="web" if first else "chat", question=question,
        answer=response.model_dump(mode="json"),
        facts=[f.model_dump(mode="json") for f in known.values() if f.url is None],
        evidence_ids=response.evidence_ids, llm_model=llm.model, seconds=seconds,
    )
    session.add(saved)
    session.commit()
    session.refresh(saved)
    return saved
