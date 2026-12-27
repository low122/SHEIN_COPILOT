from fastapi import APIRouter, HTTPException

from app.dependencies import StoreDep
from app.schemas import BaselineScore, ItemDetail

router = APIRouter(prefix="/items", tags=["items"])


@router.get("/{item_id}", response_model=ItemDetail)
def get_item(item_id: str, store: StoreDep):
    item = store.items.get(item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="找不到这件商品")
    return {"item": item, "baseline": store.scores.get(item_id)}


@router.get("/{item_id}/baseline", response_model=BaselineScore)
def get_baseline(item_id: str, store: StoreDep):
    baseline = store.scores.get(item_id)
    if baseline is None:
        raise HTTPException(status_code=404, detail="找不到该商品的基准得分")
    return baseline