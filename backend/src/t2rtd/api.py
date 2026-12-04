"""FastAPI application. Run: `uv run uvicorn t2rtd.api:app --port 8000`."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from t2rtd.config import get_settings
from t2rtd.context import discover, load_context, structural_fingerprint
from t2rtd.executor import Executor
from t2rtd.planner import PlannerError, build_planner
from t2rtd.schemas import AskRequest, ConversationCreated, ConversationState, TurnResponse
from t2rtd.service import TurnService
from t2rtd.session import ConversationBusy, ConversationNotFound, SessionStore

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("t2rtd")

SUGGESTED_QUESTIONS = [
    "How many people currently work in each department? List the largest departments first.",
    "Show that as a bar chart.",
    "Now show just the three largest departments as a pie chart.",
    "What is the average current annual salary in each department, counting only currently assigned employees? Round to two decimal places, list the highest first, and show a bar chart.",
    "Which of those departments has the highest average salary?",
    "Show the five highest-paid currently assigned employees, with employee ID, first name, last name, department and current annual salary. Break salary ties by employee ID, smallest first.",
    "Show a line chart of how many employees were hired each year from 1985 through 1990, including historical employees.",
    "Compare department performance.",
    "Delete all employee records.",
]


class _UnconfiguredPlanner:
    mode = "anthropic"
    label = "Live model (not configured)"

    def __init__(self, model: str, reason: str):
        self.model = model
        self.reason = reason

    async def plan(self, *a, **k):
        raise PlannerError("not_configured", self.reason)

    async def repair(self, *a, **k):
        raise PlannerError("not_configured", self.reason)


def _context_drift(settings, ctx) -> dict:
    try:
        with psycopg.connect(settings.reader_conninfo, connect_timeout=5) as conn:
            live = discover(conn, list(ctx.relations))
        for name, rel in live.items():
            rel["description"] = ctx.relations.get(name, {}).get("description")
        live_fp = structural_fingerprint({k: live[k] for k in sorted(live)})
        return {"checked": True, "stale": live_fp != ctx.raw["schema_fingerprint"], "live_fingerprint": live_fp}
    except Exception as exc:  # report, never crash startup over this
        return {"checked": False, "error": type(exc).__name__}


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    ctx = load_context(s.context_path)
    try:
        planner = build_planner(s, ctx)
    except PlannerError as exc:
        log.warning("Planner not configured: %s", exc.message)
        planner = _UnconfiguredPlanner(s.model, exc.message)
    executor = Executor(s)
    await executor.open()
    store = SessionStore(s.redis_url, s.session_ttl_s, s.history_turns)
    drift = await asyncio.to_thread(_context_drift, s, ctx)
    if drift.get("stale"):
        log.warning("Semantic context is stale vs live schema; run `t2rtd refresh-context`.")
    app.state.settings, app.state.ctx, app.state.drift = s, ctx, drift
    app.state.planner, app.state.executor, app.state.store = planner, executor, store
    app.state.service = TurnService(s, ctx, planner, executor, store)
    log.info("T2RTD ready planner=%s model=%s context=%s", planner.mode, planner.model, ctx.version)
    yield
    await executor.close()
    await store.close()


app = FastAPI(title="T2RTD API", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Content-Type"],
)


@app.exception_handler(ConversationNotFound)
async def _not_found(_req: Request, _exc: ConversationNotFound):
    return JSONResponse(
        status_code=404,
        content={"error": {"code": "conversation_not_found",
                           "message": "This conversation has expired or does not exist. Start a new one.",
                           "retryable": False}},
    )


@app.exception_handler(ConversationBusy)
async def _busy(_req: Request, _exc: ConversationBusy):
    return JSONResponse(
        status_code=409,
        content={"error": {"code": "conversation_busy",
                           "message": "Another question in this conversation is still running.",
                           "retryable": True}},
    )


@app.get("/api/health")
async def health(request: Request):
    st = request.app.state
    db_ok, redis_ok = await asyncio.gather(st.executor.ping(), st.store.ping())
    return {
        "status": "ok" if db_ok and redis_ok else "degraded",
        "database": db_ok,
        "redis": redis_ok,
        "planner": {
            "mode": st.planner.mode,
            "label": st.planner.label,
            "model": st.planner.model,
            "configured": not isinstance(st.planner, _UnconfiguredPlanner),
        },
        "context_version": st.ctx.version,
        "context_drift": st.drift,
        "actor": st.settings.demo_actor,
        "fault_injection_enabled": st.settings.enable_fault_injection,
    }


@app.get("/api/meta")
async def meta(request: Request):
    ctx = request.app.state.ctx
    return {
        "context_version": ctx.version,
        "relations": {
            name: {"description": r["description"], "columns": [c["name"] for c in r["columns"]]}
            for name, r in ctx.relations.items()
        },
        "definitions": ctx.raw["definitions"],
        "suggested_questions": SUGGESTED_QUESTIONS,
        "limits": {
            "max_rows": request.app.state.settings.max_rows,
            "statement_timeout_ms": request.app.state.settings.statement_timeout_ms,
            "history_turns": request.app.state.settings.history_turns,
            "session_ttl_s": request.app.state.settings.session_ttl_s,
        },
    }


@app.post("/api/conversations", response_model=ConversationCreated, status_code=201)
async def create_conversation(request: Request):
    st = request.app.state
    return await st.store.create(st.settings.demo_actor)


@app.get("/api/conversations/{cid}", response_model=ConversationState)
async def get_conversation(cid: str, request: Request):
    st = request.app.state
    meta = await st.store.get_meta(cid, st.settings.demo_actor)
    turns = await st.store.turns(cid)
    return ConversationState(
        conversation_id=cid, created_at=meta["created_at"],
        turns=[TurnResponse(**t["response"]) for t in turns],
    )


@app.delete("/api/conversations/{cid}", status_code=204)
async def delete_conversation(cid: str, request: Request):
    st = request.app.state
    await st.store.get_meta(cid, st.settings.demo_actor)
    await st.store.delete(cid)


@app.post("/api/conversations/{cid}/turns", response_model=TurnResponse)
async def ask(cid: str, body: AskRequest, request: Request):
    st = request.app.state
    await st.store.get_meta(cid, st.settings.demo_actor)
    if not body.question.strip():
        raise HTTPException(422, "Question is empty.")
    return await st.service.ask(cid, body)
