from fastapi import APIRouter
from sqlmodel import select

from app.database import SessionDep
from app.models import EvidenceLog

router = APIRouter(tags=["evidence"])


@router.get("/evidence", response_model=list[EvidenceLog])
def list_evidence(session: SessionDep, item_id: str | None = None):
    query = select(EvidenceLog).order_by(EvidenceLog.fetched_at.desc())
    if item_id:
        query = query.where(EvidenceLog.item_id == item_id)
    return session.exec(query).all()
