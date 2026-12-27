"""Things 运营 should check in the listing. Found by code from the seller's attributes.
These are hints, not proof of a problem, and they never change the verdict."""

import re

# The transport attribute has fixed values, so an exact match is enough.
TRANSPORT = {
    "含膏状", "含液体", "含粉末", "含颗粒", "含气体", "含可燃固体", "含磁性",
    "含干电池", "含锂离子电池", "含锂金属电池",
}
NOT_SENSITIVE = "其他(非运输敏感品)"
MAGNETIC = re.compile(r"磁吸|磁贴|磁铁")
CHILDREN = re.compile(r"女童|男童|小童|中大童|婴儿|\d岁")
TOY = re.compile(r"^(?!宠物|成人).*(玩具|玩偶)")

SCOPE_NOTE = "这里只检查 R07 和 R10 的线索；图片、标题、侵权等不在检查范围内。"


def listing_points(attr_vals: str) -> list[str]:
    values = [v.strip() for v in attr_vals.split("；") if v.strip()]
    points = []

    if declared := [v for v in values if v in TRANSPORT]:
        points.append(f"{'、'.join(declared)}：请核查物流属性申报是否正确（R10）")
    elif NOT_SENSITIVE in values:
        if conflicts := [v for v in values if v.startswith("电池式") or MAGNETIC.search(v)]:
            points.append(f"{'、'.join(conflicts)}：但资料又写了「非运输敏感品」，请核查哪个正确（R10）")

    if young := [v for v in values if TOY.search(v) or CHILDREN.search(v)]:
        points.append(f"{'、'.join(young)}：玩具或儿童用品，请核查是否有目标市场要求的检测报告（R07）")
    return points


def listing_note(attr_vals: str) -> str:
    if not attr_vals:
        return "没有商品属性，无法检查。"
    if not listing_points(attr_vals):
        return "没有发现 R07、R10 的线索。" + SCOPE_NOTE
    return SCOPE_NOTE
