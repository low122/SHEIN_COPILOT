import csv
from pathlib import Path
from typing import Annotated

from fastapi import Depends, Request


def load_by_id(path: Path, key: str = "item_id") -> dict[str, dict]:
    with open(path, encoding="utf-8-sig") as f:
        return {row[key]: row for row in csv.DictReader(f)}


def load_by_pair(path: Path, key1: str, key2: str) -> dict[tuple[str, str], dict]:
    with open(path, encoding="utf-8-sig") as f:
        return {(row[key1], row[key2]): row for row in csv.DictReader(f)}


class DataStore:
    def __init__(self, data_dir: Path):
        self.items = load_by_id(data_dir / "train.csv")
        self.scores = load_by_id(data_dir / "baseline_scores.csv")
        self.reasons = load_by_id(data_dir / "audit_reason_dict.csv", key="code")
        self.shop_history = load_by_pair(data_dir / "shop_hist_monthly.csv", "shop_id", "batch")
        self.category_trend = load_by_pair(data_dir / "category_trend.csv", "cate_code", "batch")


def get_store(request: Request) -> DataStore:
    return request.app.state.store


StoreDep = Annotated[DataStore, Depends(get_store)]
