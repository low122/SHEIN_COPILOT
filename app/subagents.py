"""Isolated Research Subagent (inspired by dsh-tool-subagent).

Runs noisy multi-step web search in its own isolated `history=[]` agent loop,
writes full raw pages + real URLs into the shared `known` whitelist and SQLite `EvidenceLog`,
verifies quotes at the handoff boundary, and returns ONLY a compact brief to the main thread."""

from dataclasses import replace
from functools import wraps
from typing import Callable

from pydantic import BaseModel, ValidationError
from sqlmodel import Session

from app.claims import quote_problem
from app.llm import LLMClient, Tool
from app.models import EvidenceLog
from app.schemas import CitationDraft, Fact
from app.tools import RECALLS, SEARCH_TOPICS, saved_evidence_tool, web_search_tool


class ResearchFinding(BaseModel):
    topic: str
    summary: str
    citations: list[CitationDraft] = []


class ResearchBrief(BaseModel):
    findings: list[ResearchFinding] = []
    gaps: list[str] = []


RESEARCH_SUBAGENT_SYSTEM = """你是独立的跨境选品站外调研子 Agent（Research Subagent）。
你的唯一任务是替主对话收集并提炼站外证据，把干净、可核验的简报交回主对话。

## 规则
- 先调用 get_saved_web_evidence 查看团队已保存的站外证据，避免重复搜索；缺少或不够新的话题再用 search_web 补充。
- 至少覆盖一次 topic="召回与安全警告"，查这类商品（不是本商品）的召回和安全警告。
- 只能搜索风格 / 场景 / 类目的宏观趋势、法规和召回，禁止搜商品编号、销量、评价或榜单。
- 针对海外目标市场（例如欧美），不要用中国国内数据代替海外需求。
- 调研完成后必须调用 submit_research 提交精炼简报：
  - 每条 finding 控制在 50 字以内，只保留高价值结论，不要复制整段网页。
  - 每条引用必须给准确的 ref，以及从网页 text 逐字复制的连续原文 quote（保留原语言、不翻译、不跨过省略标记，并包含用到的数字）。
  - 没查到或日期存疑/无权威来源的事项写进 gaps。
"""


def _submit_research_tool(holder: list[ResearchBrief]) -> Tool:
    def submit_research(findings: list[dict] | None = None, gaps: list[str] | None = None):
        try:
            brief = ResearchBrief.model_validate({"findings": findings or [], "gaps": gaps or []})
        except ValidationError as e:
            return {"error": f"简报格式不对，请重新提交：{e}"}
        if not brief.findings and not brief.gaps:
            return {"error": "findings 和 gaps 不能同时为空"}
        holder[:] = [brief]
        return {"ok": True}

    return Tool(
        name="submit_research",
        description="完成站外调研后调用此工具，把精炼、带 ref 和逐字 quote 的调研简报交回主对话。",
        run=submit_research,
        parameters={
            "type": "object",
            "properties": {
                "findings": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "topic": {"type": "string", "enum": SEARCH_TOPICS},
                            "summary": {"type": "string", "description": "精炼结论，不超过 50 字"},
                            "citations": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "ref": {"type": "string"},
                                        "quote": {"type": "string", "description": "逐字连续原文"},
                                    },
                                    "required": ["ref", "quote"],
                                },
                            },
                        },
                        "required": ["topic", "summary", "citations"],
                    },
                },
                "gaps": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "未查到、无召回记录或日期/权威度存疑的说明",
                },
            },
            "required": ["findings", "gaps"],
        },
        final=True,
    )


def _with_subagent_steps(tool: Tool, send: Callable[[dict], None]) -> Tool:
    if tool.final:
        return tool

    @wraps(tool.run)
    def run(**args):
        if tool.name == "search_web":
            label = f'Subagent · Search the web: "{args.get("query")}"'
        else:
            label = "Subagent · Check team's saved web evidence"
        send({"type": "step", "text": label, "state": "running"})
        try:
            output = tool.run(**args)
        except Exception:
            send({"type": "step", "text": label, "state": "failed"})
            raise
        if "pages" in output:
            label += f" (pages found: {len(output['pages'])})"
        send({"type": "step", "text": label, "state": "skipped" if "error" in output else "done"})
        return output

    return replace(tool, run=run)


def verify_subagent_brief(brief: ResearchBrief, known: dict[str, Fact]) -> tuple[list[dict], int]:
    """Boundary check: verify every subagent citation against `known` before handing off to main thread.
    Real URLs remain hidden in `known`."""
    verified_findings: list[dict] = []
    dropped = 0
    for item in brief.findings:
        good_citations: list[dict] = []
        for c in item.citations:
            fact = known.get(c.ref)
            if fact is None or fact.url is None or quote_problem(c.quote, fact.value):
                dropped += 1
                continue
            good_citations.append({
                "ref": c.ref,
                "quote": c.quote.strip(),
                "authority": fact.authority,
                "published_at": fact.published_at,
                "date_note": fact.date_note,
            })
        if good_citations or not item.citations:
            verified_findings.append({
                "topic": item.topic,
                "summary": item.summary,
                "citations": good_citations,
            })
    return verified_findings, dropped


def web_research_subagent_tool(
    item: dict, question: str, llm: LLMClient, session: Session,
    known: dict[str, Fact], logs: list[EvidenceLog], reused_logs: list[EvidenceLog],
    topics: set[str], failed_tools: list[str], send: Callable[[dict], None],
) -> Tool:
    """Expose the isolated Research Subagent to the main agent as a single tool."""

    def delegate_web_research(research_goal: str):
        holder: list[ResearchBrief] = []
        sub_tools = [
            _with_subagent_steps(
                saved_evidence_tool(item["item_id"], session, known, reused_logs, topics), send
            ),
            _with_subagent_steps(
                web_search_tool(item, question, llm, session, known, logs, topics), send
            ),
            _submit_research_tool(holder),
        ]
        sub_prompt = (
            f"商品属性：{item['attr_vals']}\n"
            f"类目：{item['cate_code']}\n"
            f"运营原问题：{question}\n"
            f"主对话委派的调研目标：{research_goal}\n\n"
            "请先查团队已保存证据，再按需补充搜索（务必覆盖召回与安全警告），最后用 submit_research 提交精炼简报。"
        )
        sub_result = llm.run_agent(
            system=RESEARCH_SUBAGENT_SYSTEM,
            question=sub_prompt,
            tools=sub_tools,
            history=[],  # strictly isolated context: zero main-thread history
        )
        failed_tools.extend(sub_result.failed_tools)
        if not holder:
            return {
                "findings": [],
                "gaps": [sub_result.answer or "调研子 Agent 未返回结构化简报"],
                "topics_covered": sorted(topics),
                "recall_checked": RECALLS in topics,
            }
        verified_findings, dropped = verify_subagent_brief(holder[0], known)
        return {
            "findings": verified_findings,
            "gaps": holder[0].gaps,
            "topics_covered": sorted(topics),
            "recall_checked": RECALLS in topics,
            "dropped_unverified_citations": dropped,
        }

    return Tool(
        name="delegate_web_research",
        description=(
            "把站外调研（热度趋势、法规要求、召回与安全警告）委派给独立的 Research Subagent 执行。"
            "子 Agent 会在隔离上下文里查库存并按需联网，只返回经过原文校验的精炼简报（带 ref 和 quote）。"
        ),
        run=delegate_web_research,
        parameters={
            "type": "object",
            "properties": {
                "research_goal": {
                    "type": "string",
                    "description": "明确要子 Agent 调研的方向（例如：该品类在欧美市场的热度趋势、安全法规与召回警告）",
                },
            },
            "required": ["research_goal"],
        },
    )
