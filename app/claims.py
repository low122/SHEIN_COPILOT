"""Checks what the LLM says against its evidence. Code decides, never the LLM.

checked      something in the claim (a number, a code, 放行/驳回...) was found in the source: see `verified`
inference    the source is real, but code can't confirm the conclusion: the human has to judge it
problem      the claim or its quote doesn't match the source
no_evidence  nothing was cited

"checked" still doesn't prove the reasoning: only the items in `verified` were compared."""

import re

from app.figures import codes, date_figures, figures, has_code, same_figure
from app.schemas import Citation, Claim, ClaimDraft, Fact

MIN_QUOTE_LENGTH = 8
REASON_CODE = re.compile(r"R\d\d")
APPROVE_CUTOFF = 0.5  # a fixed rule from the prompt, so it needs no citation
INTERNAL_ID = re.compile(r"H-\d+|[SGCBR]\d+|CG\d+")  # item, shop, supplier, category, batch, reason code
CJK = r"[\u3000-\u30ff\u4e00-\u9fff\uff00-\uffef]"


def plain(text: str) -> str:
    """Ignore only case, line breaks, markdown marks and quote styles. Digits and punctuation stay."""
    text = text.lower().translate(str.maketrans("’‘“”–—", "''\"\"--", "*#`\\"))
    text = re.sub(r"[\s|]+", " ", text)
    return re.sub(rf"(?<={CJK}) | (?={CJK})", "", text).strip()


def quote_problem(quote: str, page: str) -> str | None:
    """The quote must be on the page word for word, and must not leave out a "not" just before it."""
    quote, page = plain(quote).strip("\"'. …"), plain(page)
    if len(quote) < MIN_QUOTE_LENGTH:
        return "找不到这段引用"
    # Don't start or stop in the middle of a word or number: "20 percent" is not "120 percent".
    match = re.search(rf"(?<![0-9a-z])(?<!\d[.,]){re.escape(quote)}(?![0-9a-z])(?![.,]\d)", page)
    if not match:
        return "找不到这段引用"
    before = page[max(0, match.start() - 40):match.start()]
    if re.search(r"(\b(not(?! only)|no|never|without|cannot)\b|n't)( \w+){0,2} ?$|(不|没有|没|未|并非)$", before):
        return "这段引用漏掉了前面的否定词"
    return None


def contradictions(text: str, facts: list[Fact]) -> tuple[list[str], list[str]]:
    """Compare direction words with our own data. Returns (problems, words that match)."""
    problems, matched = [], []
    if any(f.ref.startswith("H-") for f in facts):
        return [], []  # comparing two items: one sentence can correctly say 未触发 for one and 建议 for the other

    def compare(said: str, actual: str, what: str):
        if said == actual:
            matched.append(said)
        else:
            problems.append(f"说反了：{what}是「{actual}」")

    clauses = re.split(r"[，。；,;]|但是?", text)
    trends = {f.value.partition("（")[2][:2] for f in facts if f.ref.startswith("category_trend.")}
    reasons = [f for f in facts if f.ref.startswith("model.reason")]
    mixed = len({"贡献-" in f.value for f in reasons}) > 1
    only_model = bool(facts) and all(f.ref.startswith("model.") for f in facts)

    for fact in facts:
        if fact.ref == "model.verdict":
            for clause in clauses:
                said = re.search(r"(不)?(?:建议|判为|判定为?|给出)\s*(放行|驳回)(?!线|标准|门槛)", clause)
                if said and ("爆品模型" in clause or only_model):
                    word = said[2] if not said[1] else {"放行": "驳回", "驳回": "放行"}[said[2]]
                    compare(word, fact.value, "爆品模型的建议")
        elif fact.ref.startswith("model.reason"):
            name = fact.value.partition("=")[0]
            for clause in clauses:
                if re.search(r"看不出|查不到|没有|不是|并非|未|无法", clause):
                    continue
                named = [f for f in reasons if f.value.partition("=")[0] in clause]
                if fact not in named and (named or mixed):
                    continue  # the clause is about another reason, or about reasons that disagree
                if said := re.search(r"(推高|拉高|加分)|(拉低|扣分|减分)", clause):
                    actual = "拉低" if "贡献-" in fact.value else "推高"
                    compare("推高" if said[1] else "拉低", actual, f"{name}对分数的影响")
        elif fact.ref.startswith("shop_history."):
            rate = re.search(r"爆品占比 (\d+)-", fact.value)
            if re.search(r"(从未|从没|没有|没|未曾|未)出过爆品", text) and rate and int(rate[1]) > 0:
                problems.append(f"说反了：{fact.value}")
        elif fact.ref == "signals.review":
            if said := re.search(r"(无需|不需要?|不用|不建议)[^，。]{0,4}复核|(未触发)[^，。]{0,4}复核|(?<!是否)(需要?|建议|已?触发)[^，。]{0,4}复核", text):
                status = fact.value.partition("：")[0]
                # Code never says "不需要". "数据不足，请人工看" agrees with both "未触发" and "建议人工复核".
                wrong = said[1] or (said[2] and status == "建议人工复核") or (said[3] and status == "未触发规则")
                compare(said[0] if wrong else status, status, "人工复核")

    if len(trends) == 1 and (said := re.search(r"(高于|超过|低于|不及)[^，。]{0,8}平均", text)):
        compare("高于" if said[1] in ("高于", "超过") else "低于", trends.pop(), "类目需求与自身平均相比")
    return list(dict.fromkeys(problems)), matched


def compare_with_evidence(
    text: str, facts: list[Fact], quotes: list[str], dates: list[str | None], known: list[Fact], cited: int
) -> tuple[list[str], list[str]]:
    """Returns (problems, what was found in the source)."""
    # Labels are left out: the 4 in "店铺历史（B04 之前）" must not support "上架 4 件".
    evidence = [*(f.value for f in facts), *quotes]
    sources = [n for e in evidence for n in figures(e)] + [n for d in dates for n in date_figures(d)]
    missing, verified = [], []

    for number in figures(text):
        if any(same_figure(number, s) for s in sources):
            verified.append(number.text)
        elif number.value == APPROVE_CUTOFF and not number.kind:
            pass
        elif number.kind == "count" and number.value == cited:
            pass  # "这 3 条原因": counting its own citations
        else:
            missing.append(number.text)

    cited_text = " ".join([*evidence, *(f.ref for f in facts)])
    known_text = " ".join(f"{f.ref} {f.value}" for f in known)
    for code in codes(text):
        if has_code(code, cited_text):
            if not REASON_CODE.fullmatch(code):  # R07 exists, but choosing it is the AI's advice
                verified.append(code)
        elif not (INTERNAL_ID.fullmatch(code) and (code.startswith("H-") or code in known_text)):
            missing.append(code)

    problems = ["证据里没有这些数字或编号：" + "、".join(dict.fromkeys(missing))] if missing else []
    reversed_claims, words = contradictions(text, facts)
    values = [f.value for f in facts if len(f.value) > 1 and not f.value.isascii() and f.value in text]
    values += [f.value for f in facts if f.value.isascii() and len(f.value) > 2
               and not figures(f.value) and f.value in text]
    found = list(dict.fromkeys(verified + words + values))
    return problems + reversed_claims, [f for f in found if not any(f != other and f in other for other in found)]


def check_claim(draft: ClaimDraft, known: dict[str, Fact]) -> Claim:
    citations, problems, facts, quotes, dates = [], [], [], [], []
    for cited in draft.citations:
        fact = known.get(cited.ref)
        if fact is None:
            problems.append(f"引用了不存在的证据 {cited.ref}")
            continue
        if fact.url is None:
            citations.append(Citation(**fact.model_dump()))
            facts.append(fact)
            continue
        # A web page: only the quoted words count as evidence.
        if problem := quote_problem(cited.quote, fact.value):
            problems.append(f"{cited.ref} 的网页里{problem}" if problem.startswith("找不到") else f"{cited.ref}：{problem}")
        else:
            quotes.append(cited.quote)
            dates.append(fact.published_at)
        citations.append(Citation(**fact.model_dump(exclude={"value"}), value="", quote=cited.quote.strip() or None))

    if not draft.citations:
        return Claim(text=draft.text, section=draft.section, citations=[], status="no_evidence", problems=[])
    internal = [f for f in known.values() if f.url is None]
    found_problems, verified = compare_with_evidence(
        draft.text, facts, quotes, dates, internal, len(draft.citations))
    problems += found_problems
    if any(f.source == "team memory" for f in facts):
        verified = []  # a colleague's note is an opinion: finding its words doesn't confirm them
    return Claim(
        text=draft.text, section=draft.section, citations=citations, problems=problems, verified=verified,
        status="problem" if problems else "checked" if verified else "inference",
    )


def check_text(text: str, facts: list[Fact]) -> Claim:
    """For free text without refs (the summary): compare it with all the given facts."""
    problems, verified = compare_with_evidence(text, facts, [], [], facts, 0)
    return Claim(text=text, citations=[], problems=problems, verified=verified,
                 status="problem" if problems else "checked" if verified else "inference")
