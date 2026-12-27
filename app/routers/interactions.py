from fastapi import APIRouter
from sqlmodel import select

from app.database import SessionDep
from app.models import InteractionLog

router = APIRouter(tags=["interactions"])


@router.get("/interactions", response_model=list[InteractionLog])
def list_interactions(session: SessionDep, item_id: str | None = None):
    query = select(InteractionLog).order_by(InteractionLog.created_at.desc())
    if item_id:
        query = query.where(InteractionLog.item_id == item_id)
    return session.exec(query).all()
