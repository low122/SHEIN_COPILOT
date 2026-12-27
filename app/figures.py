"""Reads numbers and codes out of a sentence, so a claim can be compared with its evidence."""

import re
from typing import NamedTuple

SCALES = {"百万": 1e6, "万": 1e4, "亿": 1e8, "thousand": 1e3, "million": 1e6, "billion": 1e9}
KINDS = {"%": "%", "％": "%", "percent": "%", "per cent": "%",
         **dict.fromkeys("件个条项款", "count"), "年": "年", "月": "月", "日": "日"}
MONTHS = ["january", "february", "march", "april", "may", "june", "july",
          "august", "september", "october", "november", "december"]
TENTHS = "一二三四五六七八九"

NUMBER = re.compile(
    r"(?P<sign>(?<![0-9a-z.%)])[+\-−])?(?P<digits>\d+(?:\.\d+)?)"
    r"(?:\s*(?P<scale>百万|万|亿|(?:thousand|million|billion)(?![a-z])))?"
    r"(?:\s*(?P<kind>%|％|per ?cent|[件个条项款年月日]))?"
)
CODE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]+-?\d[\dA-Za-z]*(?:-\d+)*")  # B04, R07, F963-23
CURRENCY = re.compile(r"(?i)(?<![a-z])(usd|eur|gbp|rmb|cny)\s*(?=\d)")


class Figure(NamedTuple):
    text: str
    value: float
    sign: str  # "+", "-" or "" when not written
    kind: str  # "%", "count", "年", "月", "日" or "" when not written
    scale: float
    places: int


def figures(text: str) -> list[Figure]:
    """2.97亿 and 297 million get the same value; 9 件 and 9% get different kinds."""
    text = CODE.sub(" ", CURRENCY.sub("", text)).lower()
    text = re.sub(r"(?<=\d),(?=\d{3})", "", text)  # 1,470 -> 1470
    text = re.sub(r"(?<=\d),(?=\d{1,2}(?!\d))", ".", text)  # European decimals: 0,2 -> 0.2
    text = re.sub(rf"([{TENTHS}])成(?![为分份员本功立年熟就交品人])",
                  lambda m: f"{TENTHS.index(m[1]) + 1}0%", text)  # 三成 -> 30%

    found = []
    matches = list(NUMBER.finditer(text))
    for i, m in enumerate(matches):
        kind, shown = m["kind"], m[0]
        following = matches[i + 1] if i + 1 < len(matches) else None
        if not kind and following and re.fullmatch(r"\s*[-–~至到]\s*", text[m.end():following.start()]):
            kind = following["kind"]  # 10-15%: the 10 is a percentage too
            shown = text[m.start():following.end()]
        scale = SCALES.get(m["scale"], 1)
        found.append(Figure(
            text=shown.strip(), value=round(float(m["digits"]) * scale, 6),
            sign=(m["sign"] or "").replace("−", "-"), kind=KINDS.get(kind, ""),
            scale=scale, places=len(m["digits"].partition(".")[2]),
        ))
    for n, month in enumerate(MONTHS, 1):
        if re.search(rf"\b{month}\b", text):
            found.append(Figure(month, n, "", "月", 1, 0))
    return found


def date_figures(published_at: str | None) -> list[Figure]:
    """A publish date supports "2026年3月", never "增长 3%"."""
    parts = re.match(r"(\d{4})-(\d{2})-(\d{2})", published_at or "")
    return [Figure(p, int(p), "", kind, 1, 0) for p, kind in zip(parts.groups(), "年月日")] if parts else []


def same_figure(claimed: Figure, source: Figure) -> bool:
    if claimed.sign and source.sign and claimed.sign != source.sign:
        return False
    if claimed.kind and source.kind and claimed.kind != source.kind:
        return False
    if claimed.value == source.value:
        return True
    # Large amounts may be rounded: 4.98亿 is fine for 498.10 million.
    return claimed.scale > 1 and round(source.value / claimed.scale, claimed.places) == round(
        claimed.value / claimed.scale, claimed.places)


def codes(text: str) -> list[str]:
    return CODE.findall(CURRENCY.sub("", text))


def has_code(code: str, evidence: str) -> bool:
    """EN71 is found in "EN 71-1", but not in "EN 710"."""
    def join(s: str) -> str:
        return re.sub(r"(?<=[a-z])[\s-]+(?=\d)", "", s.lower())

    return bool(re.search(rf"(?<![a-z0-9]){re.escape(join(code))}(?![a-z0-9])", join(evidence)))
