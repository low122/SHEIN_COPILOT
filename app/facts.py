"""Internal evidence. Every value the LLM may cite is a Fact with a `ref`.
The LLM only cites the ref; label, value and source always come from here."""

from app.dependencies import DataStore
from app.listing import listing_note, listing_points
from app.schemas import Fact, Item
from app.signals import SHOP_MIN_RATE, SHOP_MIN_SKU, compute_signals, evidence_strength, explain_review, past_hit_rates

BATCHES = ["B01", "B02", "B03", "B04", "B05", "B06", "B07"]

ITEM_LABELS = {
    "attr_vals": "商品属性（商家填写）",
    "cate_code": "叶子类目",
    "cate_group": "类目大类",
    "shop_id": "店铺",
    "supplier_id": "供应商",
    "supplier_region": "供应商地区",
    "fulfillment_mode": "合作模式",
    "price": "站内参考价",
    "has_price_ref": "是否有站内比价（1=有）",
    "n_attr_rows": "属性条数（-1=缺失）",
    "n_attr_types": "属性种类数（-1=缺失）",
    "is_complete": "素材完备标记（1=完备）",
    "listing_batch": "上架批次",
    "score_band": "店铺评分（不是商品评分）",
    "onsale_band": "店铺在售商品数规模（b00小→b09大）",
    "follow_band": "店铺关注人数规模（b00小→b09大）",
    "is_old_shop": "老店标记（1=是，-1=未知）",
    "is_fashion_shop": "时尚店标记（1=是，-1=未知）",
    "is_quality_shop": "品质店标记（1=是，-1=未知）",
    "is_potential_shop": "潜力店标记（1=是，-1=未知）",
    "is_kol_shop": "KOL 店标记（1=是，-1=未知）",
    "is_mid_price_shop": "中价店标记（1=是，-1=未知）",
    "shop_level": "店铺层级（按采购额）",
    "shop_main_cate": "店铺主营类目",
    "supplier_layer": "供应商分层",
}


def allowed_batches(item: dict) -> list[str]:
    """Batches up to the listing batch. Anything later would be time travel."""
    return BATCHES[: BATCHES.index(item["listing_batch"]) + 1]


def item_facts(item_id: str, store: DataStore) -> list[Fact]:
    visible = Item.model_validate(store.items[item_id]).model_dump(mode="json")
    return [
        Fact(ref=f"item.{name}", label=label, value=str(visible[name]), source="train.csv")
        for name, label in ITEM_LABELS.items()
        if visible[name] not in (None, "")
    ]


def model_facts(item_id: str, store: DataStore) -> list[Fact]:
    baseline = store.scores[item_id]
    source = "baseline_scores.csv"
    facts = [
        Fact(ref="model.verdict", label="爆品模型建议", value=baseline["verdict"], source=source),
        Fact(ref="model.score", label="爆品模型分数（0–1，≥0.5 才放行）", value=baseline["score"], source=source),
    ]
    for n, reason in enumerate(baseline["top3_reasons"].split("；"), start=1):
        effect = "拉低分数" if "贡献-" in reason else "推高分数"
        facts.append(Fact(ref=f"model.reason{n}", label=f"爆品模型原因 {n}（{effect}）", value=reason, source=source))
    return facts


def shop_history_facts(item_id: str, store: DataStore) -> list[Fact]:
    item = store.items[item_id]
    facts = []
    for batch in allowed_batches(item):
        row = store.shop_history[(item["shop_id"], batch)]
        facts.append(Fact(
            ref=f"shop_history.{batch}",
            label=f"店铺历史（{batch} 之前{'，本商品上架时的最新状态' if batch == item['listing_batch'] else ''}）",
            value=f"累计上架 {row['cum_sku']} 件，爆品占比 {row['hit_rate_band']}",
            source="shop_hist_monthly.csv",
        ))
    return facts


def category_trend_facts(item_id: str, store: DataStore) -> list[Fact]:
    item = store.items[item_id]
    facts = []
    for batch in allowed_batches(item):
        row = store.category_trend.get((item["cate_code"], batch))
        if row and row["demand_index"]:
            index = float(row["demand_index"])
            compared = "高于" if index > 100 else "低于" if index < 100 else "等于"
            facts.append(Fact(
                ref=f"category_trend.{batch}",
                label=f"类目需求指数（{batch} 之前，100=该类目自身平均）",
                value=f"{row['demand_index']}（{compared}自身平均）",
                source="category_trend.csv",
            ))
    return facts


def signal_facts(item_id: str, store: DataStore) -> list[Fact]:
    verdict = store.scores[item_id]["verdict"]
    item = store.items[item_id]
    signals = compute_signals(item, verdict, store)
    past = past_hit_rates(store, item["listing_batch"])
    base_rate = f"平均 {past['全部']}%" if past else "没有更早的批次，算不出比例"
    if "建议人工复核" in past:
        base_rate += f"；店铺历史 ≥{SHOP_MIN_SKU} 件且爆品占比 ≥{SHOP_MIN_RATE}% 的为 {past['建议人工复核']}%"
    source = "app/signals.py"
    return [
        Fact(
            ref="signals.review",
            label="是否需要人工复核",
            value=explain_review(signals, verdict, past),
            source=source,
        ),
        Fact(
            ref="signals.base_rate",
            label="被驳回商品的爆品比例（只统计更早的批次）",
            value=base_rate,
            source=source,
        ),
    ]


def listing_facts(item_id: str, store: DataStore) -> list[Fact]:
    attr_vals = store.items[item_id]["attr_vals"]
    source = "app/listing.py"
    return [
        *(Fact(ref=f"listing.{n}", label="上架资料里要核查的点", value=point, source=source)
          for n, point in enumerate(listing_points(attr_vals), start=1)),
        Fact(ref="listing.note", label="上架资料检查的范围", value=listing_note(attr_vals), source=source),
    ]


def strength_facts(item_id: str, store: DataStore) -> list[Fact]:
    item, baseline = store.items[item_id], store.scores[item_id]
    source = "app/signals.py"
    if baseline["verdict"] != "驳回":
        note = "爆品模型建议放行的商品，没有计算证据强弱"
    elif not (strength := evidence_strength(item, float(baseline["score"]), store)):
        note = "没有更早的批次可以比较，无法判断证据强弱"
    else:
        for side in ("支持放行", "支持驳回"):
            if side not in [s for s, _ in strength]:
                strength.append((side, f"没有找到明显{side}的数据"))
        return [
            Fact(ref=f"strength.{n}", label=side, value=sentence, source=source)
            for n, (side, sentence) in enumerate(strength, start=1)
        ]
    return [Fact(ref="strength.note", label="证据强弱", value=note, source=source)]


def other_item_facts(other_id: str, store: DataStore) -> list[Fact]:
    """A second item, to compare with. The refs start with its ID, so the two can't be mixed up."""
    basics = [f for f in item_facts(other_id, store)
              if f.ref in ("item.attr_vals", "item.cate_group", "item.price", "item.listing_batch")]
    found = [
        *basics,
        *model_facts(other_id, store)[:2],  # verdict and score
        signal_facts(other_id, store)[0],  # review status
        shop_history_facts(other_id, store)[-1],
        *category_trend_facts(other_id, store)[-1:],
        *strength_facts(other_id, store),
        *listing_facts(other_id, store),
    ]
    return [f.model_copy(update={"ref": f"{other_id}.{f.ref}", "label": f"{other_id} 的{f.label}"}) for f in found]


def reason_code_facts(store: DataStore) -> list[Fact]:
    return [
        Fact(ref=f"reason_code.{code}", label=f"理由码 {code} {r['name']}", value=r["desc"], source="audit_reason_dict.csv")
        for code, r in store.reasons.items()
    ]
