"""FastAPI entrypoint: JSON API under /api, compiled React app at /."""

from __future__ import annotations

import json
import logging
import time
import uuid
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .agent import run_agent
from .auth import UserContext, get_user
from .config import Settings, get_settings
from .data import get_backend
from .guardrails import GuardrailViolation, check_question
from .llm import get_llm
from .schemas import AgentAnswer, ChatRequest, ChatResponse, Me, TraceEvent


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": round(record.created, 3),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for key in ("request_id", "path", "status", "latency_ms", "user"):
            if hasattr(record, key):
                payload[key] = getattr(record, key)
        return json.dumps(payload)


_handler = logging.StreamHandler()
_handler.setFormatter(JsonFormatter())
logging.basicConfig(level=logging.INFO, handlers=[_handler], force=True)
log = logging.getLogger("lakehouse_copilot")

app = FastAPI(title="Lakehouse Copilot", version="1.0.0")


@app.middleware("http")
async def request_context(request: Request, call_next):
    request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
    request.state.request_id = request_id
    t0 = time.perf_counter()
    response = await call_next(request)
    latency = int((time.perf_counter() - t0) * 1000)
    response.headers["x-request-id"] = request_id
    if request.url.path.startswith("/api"):
        log.info(
            "request",
            extra={
                "request_id": request_id,
                "path": request.url.path,
                "status": response.status_code,
                "latency_ms": latency,
                "user": request.headers.get("x-forwarded-email", "-"),
            },
        )
    return response


@app.get("/api/health")
def health(settings: Settings = Depends(get_settings)) -> dict:
    return {"status": "ok", "mode": settings.mode}


@app.get("/api/me", response_model=Me)
def me(user: UserContext = Depends(get_user), settings: Settings = Depends(get_settings)) -> Me:
    return Me(email=user.email, user_name=user.user_name, mode=settings.mode)


@app.post("/api/chat", response_model=ChatResponse)
def chat(
    body: ChatRequest,
    request: Request,
    user: UserContext = Depends(get_user),
    settings: Settings = Depends(get_settings),
) -> ChatResponse:
    t0 = time.perf_counter()
    request_id = request.state.request_id
    llm = get_llm(settings, user)

    try:
        question = check_question(body.question, settings.max_question_chars)
    except GuardrailViolation as e:
        return ChatResponse(
            request_id=request_id,
            answer=AgentAnswer(answer=f"I can't run that request: {e}", confidence="low"),
            trace=[TraceEvent(step=0, kind="guardrail", name="input_check", summary=str(e))],
            model=llm.name,
            total_latency_ms=int((time.perf_counter() - t0) * 1000),
        )

    backend = get_backend(user, settings)
    try:
        result = run_agent(question, body.history, backend, llm, settings)
    except Exception as e:  # LLM endpoint down, auth expired, etc.
        log.exception("agent_failed", extra={"request_id": request_id})
        raise HTTPException(status_code=502, detail=f"Agent failed: {type(e).__name__}") from e

    assert result.answer is not None
    return ChatResponse(
        request_id=request_id,
        answer=result.answer,
        tables=result.tables,
        trace=result.trace,
        model=llm.name,
        total_latency_ms=int((time.perf_counter() - t0) * 1000),
    )


# ---- static frontend ------------------------------------------------------

DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"

if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        return FileResponse(DIST / "index.html")
