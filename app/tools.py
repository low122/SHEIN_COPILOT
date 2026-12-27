import re
from datetime import datetime, timezone
from time import monotonic
from typing import Callable

from pydantic import ValidationError
from sqlmodel import Session, select

from app import facts
from app.dependencies import DataStore
from app.llm import SEARCH_SECONDS, LLMClient, Tool, within
from app.models import EvidenceLog
from app.schemas import Claim, ClaimDraft, Fact


def item_data_tools(item_id: str, store: DataStore, known: dict[str, Fact]) -> list[Tool]:
    """Tools the agent can call for ONE item. The item is fixed here; only get_other_item
    can read another one, and only if it was listed in the same batch or earlier. facts.py only
    returns data from batches up to the listing batch (no time travel). `tier` is never exposed.
    Every fact returned is added to `known`: only those can be cited."""

    def lookup(get_facts: Callable[[], list[Fact]]) -> Callable[[], dict]:
        def run():
            found = get_facts()
            known.update({f.ref: f for f in found})
            return {"facts": [f.model_dump(include={"ref", "label", "value"}) for f in found]}

        return run

    def get_other_item(other_id: str):
        if other_id == item_id:
            return {"error": "这就是当前商品，请用其他工具"}
        if other_id not in store.items or other_id not in store.scores:
            return {"error": f"找不到商品 {other_id}"}
        if store.items[other_id]["listing_batch"] > store.items[item_id]["listing_batch"]:
            return {"error": f"{other_id} 上架比当前商品晚，不能用来比较"}
        return lookup(lambda: facts.other_item_facts(other_id, store))()

    return [
        Tool("get_item_fields", "商品上架当天可见的全部字段（属性、价格、类目、店铺画像）",
             lookup(lambda: facts.item_facts(item_id, store))),
        Tool("get_model_verdict", "爆品模型的分数、放行/驳回建议和前三个原因",
             lookup(lambda: facts.model_facts(item_id, store))),
        Tool("get_shop_history", "店铺在本商品上架前各批次的历史：商品数、爆品占比",
             lookup(lambda: facts.shop_history_facts(item_id, store))),
        Tool("get_category_trend", "类目在本商品上架前各批次的需求指数（100=该类目自身平均）",
             lookup(lambda: facts.category_trend_facts(item_id, store))),
        Tool("get_risk_signals", "代码算出的风险：是否需要人工复核、判断规则，以及上架资料里要核查的点（物流属性、资质）",
             lookup(lambda: [*facts.signal_facts(item_id, store), *facts.listing_facts(item_id, store)])),
        Tool("get_evidence_strength", "运营不同意爆品模型、或者问支持 / 反对的证据时用：每个事实支持放行还是支持驳回（按历史爆品比例计算），以及还要核查的资料",
             lookup(lambda: [*facts.strength_facts(item_id, store), *facts.listing_facts(item_id, store)])),
        Tool("get_reason_codes", "12 类标准审款理由码 R01–R12 及其含义",
             lookup(lambda: facts.reason_code_facts(store))),
        Tool("get_other_item", "读取另一件商品的数据，用来和当前商品比较。只在运营给出另一个商品编号时使用",
             get_other_item,
             parameters={
                 "type": "object",
                 "properties": {"other_id": {"type": "string", "description": "另一件商品的编号，例如 H-000186"}},
                 "required": ["other_id"],
             }),
    ]


RECALLS = "召回与安全警告"
SEARCH_TOPICS = ["热度趋势", "法规要求", RECALLS, "零售观察", "物流与其他"]
MAX_PAGE_CHARS = 2500
PAGE_HEAD_CHARS = 1700
PAGE_TAIL_CHARS = 800
MAX_SAVED_PAGES = 6


def prune_page_text(text: str, limit: int = MAX_PAGE_CHARS) -> str:
    """Deterministic head+tail pruner for oversized web pages.
    Full raw text stays in EvidenceLog and `known[ref].value` for exact quote verification."""
    if len(text) <= limit:
        return text
    head = min(PAGE_HEAD_CHARS, limit * 2 // 3)
    tail = min(PAGE_TAIL_CHARS, limit - head)
    omitted = len(text) - head - tail
    return (
        f"{text[:head]}\n\n"
        f"[... 已省略中间 {omitted} 字，引用 quote 时请勿跨过此标记 ...]\n\n"
        f"{text[-tail:]}"
    )


def saved_evidence_tool(
    item_id: str, session: Session, known: dict[str, Fact],
    reused_logs: list[EvidenceLog], topics: set[str],
) -> Tool:
    """Read-only lookup of web evidence previously fetched by any teammate for this item."""

    def get_saved_web_evidence(topic: str | None = None):
        if topic is not None and topic not in SEARCH_TOPICS:
            return {"error": f"topic 只能是 {'、'.join(SEARCH_TOPICS)}"}
        saved_logs = session.exec(
            select(EvidenceLog).where(EvidenceLog.item_id == item_id).order_by(EvidenceLog.id.desc())
        ).all()
        seen_urls: set[str] = set()
        pages: list[dict] = []
        used_log_ids: set[int] = {log.id for log in reused_logs if log.id is not None}

        for log in saved_logs:
            fetched = log.fetched_at.replace(tzinfo=timezone.utc).astimezone().date().isoformat()
            log_matched = False
            for page in log.sources:
                page_topic = page.get("topic")
                if topic and page_topic != topic:
                    continue
                url_key = page["uri"].split("#")[0]
                if url_key in seen_urls:
                    continue
                seen_urls.add(url_key)
                log_matched = True
                if page_topic:
                    topics.add(page_topic)
                known[page["ref"]] = Fact(
                    ref=page["ref"], label=page["title"], value=page["text"], source="web",
                    url=page["uri"], published_at=page.get("published_at"),
                    date_note=page.get("date_note"), authority=page.get("authority"),
                )
                pages.append({
                    "ref": page["ref"],
                    "topic": page_topic,
                    "fetched_at": fetched,
                    "title": page["title"],
                    "published_at": page.get("published_at"),
                    "date_note": page.get("date_note"),
                    "authority": page.get("authority"),
                    "text": prune_page_text(page["text"]),
                })
                if len(pages) >= MAX_SAVED_PAGES:
                    break
            if log_matched and log.id is not None and log.id not in used_log_ids:
                reused_logs.append(log)
                used_log_ids.add(log.id)
            if len(pages) >= MAX_SAVED_PAGES:
                break

        if not pages:
            return {"pages": [], "note": "团队此前没有为这件商品保存过相关站外搜索记录"}
        return {"pages": pages}

    return Tool(
        name="get_saved_web_evidence",
        description=(
            "查看团队此前已经为这件商品保存过的站外网页证据（只读，不产生新的联网搜索）。"
            "运营问到召回、法规、站外热度时先用这个工具查库存。"
        ),
        run=get_saved_web_evidence,
        parameters={
            "type": "object",
            "properties": {
                "topic": {
                    "type": "string",
                    "enum": SEARCH_TOPICS,
                    "description": "可选：只看某一类话题的已保存网页；不传则返回全部话题（按最新去重）",
                },
            },
        },
    )
ANY_ID = re.compile(r"(?<![a-z0-9])(h-\d{4,}|[sgc]\d{4,}|cg-\w+)", re.I)  # item, shop, supplier, category
RESULT_WORDS = re.compile(
    r"best[- ]?sell|top[- ]?sell|hot[- ]?sell|units? sold|sold out|sales (rank|volume|figure|data|number)|"
    r"\b(customer|product|buyer|user|amazon) (reviews?|ratings?)|star ratings?|\bshein\b|\bsite:|"
    r"销量|销售额|热销|畅销|评价|评论|好评|榜单|排行|排名", re.I)
PRODUCT_PAGE = re.compile(  # one product in an online shop: can show its sales and reviews
    r"amazon\.[^?]*/(dp|gp/product)/|aliexpress\.[^?]*/item/|alibaba\.com/product|walmart\.com/ip/|"
    r"etsy\.com/[^?]*listing/|ebay\.[^?]*/itm/|tiktok\.com/(shop|view/product)|"
    r"//([\w-]+\.)*(shein|temu|shopee|lazada)\.", re.I)


def search_problem(query: str, topic: str) -> str | None:
    """Outside data may describe a style, scene or category, never this product's own results."""
    if topic not in SEARCH_TOPICS:
        return f"topic 只能是 {'、'.join(SEARCH_TOPICS)}"
    if ANY_ID.search(query):
        return "搜索词不能包含商品、店铺、供应商或类目编号。请改搜风格 / 场景 / 类目"
    if found := RESULT_WORDS.search(query):
        return f"搜索词不能包含「{found[0]}」：不能查销量、评价或榜单。请改搜风格 / 场景 / 类目的趋势、法规或召回"
    return None


def date_note(page: dict) -> str | None:
    """The search tool's date is often the last update, not the day the page was written."""
    if not page["published_at"]:
        return "没有日期"
    date = page["published_at"][:7]
    if page["published_at"][:10] > datetime.now(timezone.utc).date().isoformat():
        return "日期存疑：晚于抓取时间"
    in_url = re.search(r"/(20\d\d)[/-](0[1-9]|1[0-2])(?!\d)", page["uri"])
    if in_url:
        months = [int(y) * 12 + int(m) for y, m in (date.split("-"), in_url.groups())]
        if abs(months[0] - months[1]) > 1:
            return f"日期存疑：网址里写的是 {in_url[1]}-{in_url[2]}"
    return None


def web_search_tool(
    item: dict, question: str, llm: LLMClient, session: Session,
    known: dict[str, Fact], logs: list[EvidenceLog], topics: set[str],
) -> Tool:
    """Web search for MACRO trends only. Every search is saved to evidence_log.
    Each page becomes its own Fact, so a claim points to one page, not to a whole search."""

    gave_up, time_left = False, SEARCH_SECONDS

    def search_web(query: str, topic: str = ""):
        nonlocal gave_up, time_left
        if gave_up:
            return {"error": "站外搜索暂时不可用，不要再搜索。请用已有的数据回答，并说明没有查到站外信息"}
        if problem := search_problem(query, topic):
            return {"error": problem}
        started = monotonic()
        try:
            result = within(time_left, lambda: llm.web_search(query))
        except Exception:
            gave_up = True  # don't make 运营 wait for more searches that will fail too
            raise
        time_left -= monotonic() - started
        topics.add(topic)
        pages = [p for p in result.sources if not PRODUCT_PAGE.search(p["uri"])]
        dropped = len(result.sources) - len(pages)
        text = "\n\n".join(f"{p['title']}\n{p['text']}" for p in pages) if dropped else result.text
        log = EvidenceLog(item_id=item["item_id"], question=question, query=query, result_text=text)
        session.add(log)
        session.commit()
        session.refresh(log)

        log.sources = [
            {
                "ref": f"web.{log.id}.{n}", **page, "topic": topic, "supports": [],
                "date_note": date_note(page),
                "why_allowed": f"用途：{topic}（选品助手自己分类）。代码检查过：搜索词没有编号，也没有销量 / 评价 / 榜单类的词；"
                               f"网址不是常见电商的商品页（去掉了 {dropped} 个）。网页内容没有检查",
            }
            for n, page in enumerate(pages, start=1)
        ]
        session.add(log)
        session.commit()
        session.refresh(log)
        logs.append(log)

        for page in log.sources:
            known[page["ref"]] = Fact(
                ref=page["ref"], label=page["title"], value=page["text"], source="web",
                url=page["uri"], published_at=page["published_at"], date_note=page["date_note"], authority=page["authority"],
            )
        if not log.sources:
            return {"pages": [], "note": "没有找到足够相关的网页"}
        keys = ("ref", "title", "published_at", "date_note", "authority")
        return {
            "pages": [
                {**{k: page[k] for k in keys}, "text": prune_page_text(page["text"])}
                for page in log.sources
            ]
        }

    return Tool(
        name="search_web",
        description=(
            "到站外搜索风格 / 场景 / 类目层面的宏观热度和趋势（例如 '解压玩具 2026 流行趋势'）。"
            "禁止搜索销量、评价或榜单，搜索词里有这类词会被拒绝。每次搜索都会记入证据日志。"
        ),
        run=search_web,
        parameters={
            "type": "object",
            "properties": {"query": {"type": "string", "description": "英文搜索词，描述风格/场景/类目和目标市场"},
                           "topic": {"type": "string", "enum": SEARCH_TOPICS}},
            "required": ["query", "topic"],
        },
    )


def submit_answer_tool(drafts: list[ClaimDraft]) -> Tool:
    """The agent must answer through this tool, so every statement arrives with its refs."""

    def submit_answer(claims: list[dict] | None = None):
        try:
            parsed = [ClaimDraft.model_validate(c) for c in claims or []]
        except ValidationError as e:
            return {"error": f"格式不对，请重新提交：{e}"}
        if not parsed:
            return {"error": "claims 不能为空"}
        drafts[:] = parsed
        return {"ok": True}

    return Tool(
        name="submit_answer",
        description="查完数据后，用这个工具提交最终回答。每个要点一条 claim，按 section 分组，并列出支持它的证据。",
        run=submit_answer,
        parameters={
            "type": "object",
            "properties": {"claims": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "section": {"type": "string", "description": "这一条所属的小标题，例如 结论 / 爆品模型的原因 / 店铺 / 类目需求 / 站外趋势 / 查不到的信息"},
                        "text": {"type": "string", "description": "一个要点，不超过 40 字，不要写序号，不要把 ref 写进句子里"},
                        "citations": {
                            "type": "array",
                            "description": "支持这句话的证据；没有证据就留空数组",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "ref": {"type": "string", "description": "工具返回的 ref 原文"},
                                    "quote": {"type": "string", "description": "仅网页证据必填：从该网页 text 里逐字复制的一段连续原文，不翻译、不改写、不省略"},
                                },
                                "required": ["ref"],
                            },
                        },
                    },
                    "required": ["section", "text", "citations"],
                },
            }},
            "required": ["claims"],
        },
        final=True,
    )


def save_supported_claims(claims: list[Claim], logs: list[EvidenceLog], session: Session) -> None:
    """Write back which claim each web page was used for."""
    for log in logs:
        log.sources = [
            {**page, "supports": [
                {"claim": claim.text, "quote": c.quote, "status": claim.status}
                for claim in claims for c in claim.citations if c.ref == page["ref"]
            ]}
            for page in log.sources
        ]
        session.add(log)
    session.commit()
