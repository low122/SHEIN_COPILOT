from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse

from app.dependencies import StoreDep

router = APIRouter(tags=["ui"])

INDEX_HTML = Path(__file__).resolve().parent.parent / "static" / "index.html"


@router.get("/", include_in_schema=False)
def index():
    return FileResponse(INDEX_HTML)


@router.get("/reason-codes")
def list_reason_codes(store: StoreDep) -> list[dict[str, str]]:
    return list(store.reasons.values())
