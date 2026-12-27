from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.config import DATA_DIR, settings
from app.database import create_db_and_tables
from app.dependencies import DataStore
from app.llm import DeepSeekClient, LLMError
from app.routers import chat, evidence, interactions, items, notes, overrides, triage, ui


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.store = DataStore(DATA_DIR)
    create_db_and_tables()
    app.state.llm = DeepSeekClient(settings.deepseek_api_key, settings.deepseek_model)
    yield


app = FastAPI(title="选品助手 Copilot", lifespan=lifespan)


@app.exception_handler(LLMError)
def llm_failed(request: Request, error: LLMError):
    return JSONResponse(status_code=503, content={"detail": str(error)})


app.include_router(items.router)
app.include_router(overrides.router)
app.include_router(notes.router)
app.include_router(triage.router)
app.include_router(chat.router)
app.include_router(evidence.router)
app.include_router(interactions.router)
app.include_router(ui.router)
