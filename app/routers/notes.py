from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException
from sqlmodel import Session

from app.database import SessionDep
from app.dependencies import DataStore, StoreDep
from app.memory import MAX_NOTES, item_scopes, related_notes, scope_sizes
from app.models import TeamNote, TeamNoteCreate, TeamNoteRetire
from app.schemas import ItemNotes

router = APIRouter(tags=["team memory"])


def find_item(item_id: str, store: DataStore) -> dict:
    if item_id not in store.items:
        raise HTTPException(status_code=404, detail="找不到这件商品")
    return store.items[item_id]


def save(note: TeamNote, session: Session) -> TeamNote:
    session.add(note)
    session.commit()
    session.refresh(note)
    return note


@router.get("/items/{item_id}/notes", response_model=ItemNotes)
def list_notes(item_id: str, store: StoreDep, session: SessionDep):
    item = find_item(item_id, store)
    notes = related_notes(item, store, session)
    return {
        "notes": [n for n in notes if n.retired_at is None],
        "retired": [n for n in notes if n.retired_at is not None],
        "ai_limit": MAX_NOTES,
        "scopes": [{"applies_to": kind, "value": value, "items": scope_sizes(store)[(kind, value)]}
                   for kind, value in item_scopes(item)],
    }


@router.post("/items/{item_id}/notes", response_model=TeamNote, status_code=201)
def create_note(item_id: str, body: TeamNoteCreate, store: StoreDep, session: SessionDep):
    if (body.applies_to, body.value) not in item_scopes(find_item(item_id, store)):
        raise HTTPException(status_code=400, detail="适用范围必须来自这件商品")
    return save(TeamNote.model_validate(body, update={"item_id": item_id}), session)


@router.post("/notes/{note_id}/retire", response_model=TeamNote)
def retire_note(note_id: int, body: TeamNoteRetire, session: SessionDep):
    """The AI stops using the note, but it stays in the database."""
    note = session.get(TeamNote, note_id)
    if note is None:
        raise HTTPException(status_code=404, detail="找不到这条团队记忆")
    if note.retired_at is not None:
        raise HTTPException(status_code=400, detail="这条团队记忆已经停用")
    note.retired_at, note.retired_by = datetime.now(timezone.utc), body.retired_by
    return save(note, session)
