from collections import Counter
from functools import cache
from typing import Literal

from pydantic import BaseModel

from app.dependencies import DataStore

# Used to choose the rule, never shown to the LLM or 运营 (they get past_hit_rates).
# Measured on the 19,163 items the baseline model rejected (train.csv, B01–B05):
#   all rejected items           -> 17.8% turned out to be hits (S/A)
#   shop cum_sku >= 3, rate >= 30% -> 28.5% (1,644 items)
#   category demand_index >= 120   -> 21.6% (2,823 items, weak)
#   category demand rising >= 1.2x -> 17.5% (no signal, so not used)
SHOP_MIN_SKU = 3
SHOP_MIN_RATE = 30
DEMAND_HIGH = 120.0
MIN_GAP = 3  # percentage points from the average before a fact counts as support for one side

ReviewStatus = Literal["建议人工复核", "数据不足，请人工看", "未触发规则"]


class ShopHistory(BaseModel):
    cum_sku: int
    hit_rate_band: str


class CategoryDemand(BaseModel):
    demand_index: float | None


class RiskSignals(BaseModel):
    shop: ShopHistory
    category: CategoryDemand
    flags: list[str]
    review_status: ReviewStatus


def band_low(band: str) -> int | None:
    """'10-15%' -> 10, '无历史' -> None"""
    return None if band == "无历史" else int(band.split("-")[0])


def compute_signals(item: dict, machine_verdict: str, store: DataStore) -> RiskSignals:
    # Row `batch == listing_batch` = the state *before* this item was listed.
    # Never read a later batch: that would be time travel.
    batch = item["listing_batch"]
    shop_row = store.shop_history[(item["shop_id"], batch)]
    cate_row = store.category_trend.get((item["cate_code"], batch), {})

    shop = ShopHistory(cum_sku=int(shop_row["cum_sku"]), hit_rate_band=shop_row["hit_rate_band"])
    demand = cate_row.get("demand_index") or None
    category = CategoryDemand(demand_index=float(demand) if demand else None)

    flags = []
    rate = band_low(shop.hit_rate_band)
    if shop.cum_sku >= SHOP_MIN_SKU and rate is not None and rate >= SHOP_MIN_RATE:
        flags.append("shop_high_hit_rate")
    if category.demand_index is not None and category.demand_index >= DEMAND_HIGH:
        flags.append("category_high_demand")

    if machine_verdict != "驳回":
        status = "未触发规则"
    else:
        status = review_group(shop)
    return RiskSignals(shop=shop, category=category, flags=flags, review_status=status)


def review_group(shop: ShopHistory) -> ReviewStatus:
    """Which of the three groups a rejected item falls into."""
    rate = band_low(shop.hit_rate_band)
    if shop.cum_sku < SHOP_MIN_SKU or rate is None:
        return "数据不足，请人工看"
    return "建议人工复核" if rate >= SHOP_MIN_RATE else "未触发规则"


def evidence_groups(item: dict, score: float, signals: RiskSignals) -> dict[str, str]:
    """What this item has -> the group of similar items it is compared with."""
    shop, demand = signals.shop, signals.category.demand_index
    band = "0.3–0.5" if score >= 0.3 else "0.1–0.3" if score >= 0.1 else "低于 0.1"
    history = f"、爆品占比 {shop.hit_rate_band}" if shop.cum_sku >= SHOP_MIN_SKU else "，太少"
    groups = {
        f"爆品模型分数 {score}": f"分数 {band}",
        f"店铺历史 {shop.cum_sku} 件{history}": review_group(shop),
        "素材已标记完备" if item["is_complete"] == "1" else "素材没有标记完备": f"素材 {item['is_complete']}",
    }
    if demand is not None:
        high = demand >= DEMAND_HIGH
        groups[f"类目需求指数 {demand}"] = f"需求{'≥' if high else '<'}{DEMAND_HIGH:.0f}"
    return groups


@cache
def past_hit_rates(store: DataStore, before_batch: str) -> dict[str, float]:
    """% of rejected items that turned out to be hits, per group (see evidence_groups) and for "全部".
    Only batches before `before_batch` count, so B01 gets an empty dict."""
    hits, total = Counter(), Counter()
    for item_id, item in store.items.items():
        if item["listing_batch"] >= before_batch:
            continue
        if item_id not in store.scores or store.scores[item_id]["verdict"] != "驳回":
            continue
        groups = evidence_groups(item, float(store.scores[item_id]["score"]), compute_signals(item, "驳回", store))
        for key in (*groups.values(), "全部"):
            total[key] += 1
            hits[key] += item["tier"] in ("S", "A")
    return {key: round(100 * hits[key] / total[key], 1) for key in total}


def evidence_strength(item: dict, score: float, store: DataStore) -> list[tuple[str, str]]:
    """(side, sentence) for each fact about a rejected item. The LLM must not guess which facts
    are strong: high category demand sounds convincing but doesn't predict hits."""
    past = past_hit_rates(store, item["listing_batch"])
    strength = []
    for has, group in evidence_groups(item, score, compute_signals(item, "驳回", store)).items():
        if group not in past:
            continue
        gap = past[group] - past["全部"]
        side = "支持放行" if gap >= MIN_GAP else "支持驳回" if gap <= -MIN_GAP else "看不出差别"
        strength.append((side, f"{has}：更早批次里，同类被驳回的商品有 {past[group]}% 是爆品，平均是 {past['全部']}%"))
    return strength


def explain_review(signals: RiskSignals, machine_verdict: str, past: dict[str, float]) -> str:
    """Why this item got its review status. Written by code: the LLM got this backwards.
    Never says "不需要": many items the rule doesn't flag are real hits."""
    shop, status = signals.shop, signals.review_status
    if machine_verdict != "驳回":
        return "未触发规则：爆品模型建议放行，复核规则只检查被驳回的商品。这不代表放行一定正确"
    if status == "建议人工复核":
        return (f"建议人工复核：爆品模型建议驳回，但店铺历史有 {shop.cum_sku} 件、爆品占比 {shop.hit_rate_band}，"
                f"达到复核条件（≥{SHOP_MIN_SKU} 件且 ≥{SHOP_MIN_RATE}%）")
    if status == "未触发规则":
        why = f"店铺爆品占比 {shop.hit_rate_band}，不到 {SHOP_MIN_RATE}%。这不代表驳回一定正确"
    else:
        why = f"店铺历史只有 {shop.cum_sku} 件，不到 {SHOP_MIN_SKU} 件，规则无法判断"
    if status in past:
        why += f"。更早批次里，同类情况被驳回的商品有 {past[status]}% 其实是爆品"
    return f"{status}：{why}"
