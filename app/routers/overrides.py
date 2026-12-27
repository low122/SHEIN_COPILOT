from fastapi import APIRouter, HTTPException
from sqlmodel import select

from app.database import SessionDep
from app.dependencies import StoreDep
from app.models import Override, OverrideCreate

router = APIRouter(tags=["overrides"])


@router.post("/items/{item_id}/overrides", response_model=Override, status_code=201)
def create_override(item_id: str, body: OverrideCreate, store: StoreDep, session: SessionDep):
    baseline = store.scores.get(item_id)
    if baseline is None:
        raise HTTPException(status_code=404, detail="找不到这件商品的爆品模型建议")
    if body.human_verdict == baseline["verdict"]:
        raise HTTPException(status_code=400, detail="运营结论和爆品模型建议相同，不算推翻")
    if body.reason_code and body.reason_code not in store.reasons:
        raise HTTPException(status_code=400, detail=f"未知理由码 {body.reason_code}")

    override = Override.model_validate(
        body, update={"item_id": item_id, "machine_verdict": baseline["verdict"]}
    )
    session.add(override)
    session.commit()
    session.refresh(override)
    return override


@router.get("/overrides", response_model=list[Override])
def list_overrides(session: SessionDep, item_id: str | None = None, reason_code: str | None = None):
    query = select(Override).order_by(Override.created_at.desc())
    if item_id:
        query = query.where(Override.item_id == item_id)
    if reason_code:
        query = query.where(Override.reason_code == reason_code)
    return session.exec(query).all()
