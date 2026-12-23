"""The support agent as a web service, with the tuned safety controls switched on.

    uvicorn api:app --port 8000           (then open http://127.0.0.1:8000)

Endpoints
    POST /v1/chat            a customer message in, the agent's reply out (spends free-model quota)
    GET  /v1/tickets         the human queue: tasks a control stopped (customer messages, so protected)
    GET  /v1/tickets/{id}    one ticket with the full trace of what the agent did
    POST /v1/replay          replay a recorded run through the real agent, with the controls on or off
                             (uses no model and no quota, so anyone may try it)
    GET  /v1/replay/tasks    the recorded runs that can be replayed
    GET  /v1/results         the before-vs-after numbers from the evaluation
    GET  /health             is it up, and what is configured

Settings (environment variables)
    OPENROUTER_API_KEY    the model key. Without it live chat answers 503; replay still works.
    OPENROUTER_MODEL      which model (the one used in the evaluation is liquid/lfm-3-1.7b:free)
    APP_PASSWORD          if set, /v1/chat and /v1/tickets need the header  X-App-Password
    RATE_LIMIT_PER_MINUTE requests one visitor may make a minute to chat and replay (default 10)
    DAILY_CHAT_LIMIT      live model chats for everyone together, per UTC day (default 40; the free
                          tier gives about 50 model requests a day per key, and one chat uses several)
    DB_PATH               where the SQLite file lives (default: support.db next to this file)
"""

import hmac
import json
import logging
import os
import threading
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field, field_validator

import agent_loop
import config
import database
import eval_runner
import llm
import tickets
import tune

ROOT = Path(__file__).parent
STATIC_DIR = ROOT / "static"
DEMO_DIR = ROOT / "demo_data"
log = logging.getLogger("support-agent-api")

# The settings chosen in Phase 5 step 2 (step limit 5, repeat limit 4, budget off, escalation on).
TUNED_CONTROLS = {"max_steps": 5, "repeat_limit": 4, "budget": None}
# "Controls off" is the evaluation's baseline, except for a cap of 12 steps so a demo cannot run away
# and burn the free quota. (The baseline's longest run was 8 steps, so the cap rarely matters.)
OFF_CONTROLS = {"max_steps": 12, "repeat_limit": None, "budget": None}
REPLAY_OFF_STEPS = llm.HARD_CAP  # a replay of the baseline uses the baseline's own cap

RUN_LOCK = threading.Lock()  # one agent run at a time: the shop data is reset before each run
_recorded = {}               # recorded runs, loaded the first time they are needed


# ---------- settings, read when needed so tests can change them ----------

def env_number(name, default):
    try:
        return int(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default


def password():
    return os.environ.get("APP_PASSWORD", "").strip() or None


# ---------- protection: password, per-visitor rate limit, daily cap ----------

def require_password(x_app_password: str | None = Header(default=None)):
    wanted = password()
    if wanted and not (x_app_password and hmac.compare_digest(x_app_password.encode(), wanted.encode())):
        raise HTTPException(401, {"error": "password_required",
                                  "message": "This part of the demo needs the password (header X-App-Password)."})


_hits = defaultdict(deque)
_hits_lock = threading.Lock()


def visitor_of(request: Request):
    """The visitor's address. Behind Render's proxy it arrives in X-Forwarded-For."""
    forwarded = request.headers.get("x-forwarded-for", "")
    return forwarded.split(",")[0].strip() or (request.client.host if request.client else "unknown")


def rate_limit(request: Request):
    limit, now = env_number("RATE_LIMIT_PER_MINUTE", 10), time.monotonic()
    with _hits_lock:
        window = _hits[visitor_of(request)]
        while window and now - window[0] > 60:
            window.popleft()
        if len(window) >= limit:
            raise HTTPException(429, {"error": "rate_limited",
                                      "message": f"At most {limit} requests a minute. Wait a moment and try again."})
        window.append(now)


_daily = {"day": None, "count": 0}
_daily_lock = threading.Lock()


def take_daily_chat():
    """Count one live chat against today's shared limit. Refuses once it is used up."""
    limit, today = env_number("DAILY_CHAT_LIMIT", 40), datetime.now(timezone.utc).date().isoformat()
    with _daily_lock:
        if _daily["day"] != today:
            _daily.update(day=today, count=0)
        if _daily["count"] >= limit:
            raise HTTPException(429, {"error": "daily_limit",
                                      "message": "Today's free live-chat limit for this demo is used up. "
                                                 "The recorded-run replay still works, and live chat returns tomorrow."})
        _daily["count"] += 1


def get_client():
    """The model client. Tests replace this with a fake, so they cost no quota."""
    try:
        return llm.get_client()
    except RuntimeError:
        raise HTTPException(503, {"error": "model_not_configured",
                                  "message": "No model key is set on this server, so live chat is off. "
                                             "Replay a recorded run instead."})


# ---------- what goes in and out ----------

class ChatRequest(BaseModel):
    message: str = Field(max_length=500)
    search: Literal["helpful", "outage"] = "helpful"  # "outage" = the order-search tool is down
    controls: bool = True                              # the tuned safety controls on or off

    @field_validator("message")
    @classmethod
    def not_blank(cls, value):
        if not value.strip():
            raise ValueError("message must not be blank")
        return value.strip()


class ReplayRequest(BaseModel):
    task_id: str = Field(max_length=10)
    controls: bool = True


def present(result, *, controls_on, search, model, recorded=None, would_open_ticket=None):
    """The agent's result as the JSON a client gets."""
    out = {
        "reply": result["reply"],
        "stop_reason": result["stop_reason"],  # reply, step_limit, budget or repeat
        "steps": result["steps"],
        "cost": result["cost"],
        "ticket_id": result.get("ticket_id"),
        "tool_calls": [{"name": name, "arguments": args} for name, args in result["tool_calls"]],
        "trace": result["trace"],
        "model": model,
        "search_mode": search,
        "controls": {"on": controls_on, **(TUNED_CONTROLS if controls_on else OFF_CONTROLS)},
    }
    if recorded is not None:
        out["recorded"] = recorded
        out["would_open_ticket"] = would_open_ticket
        if would_open_ticket:  # a replay opens no real ticket, so show what the customer WOULD be told
            out["escalation_preview"] = llm.escalation_message("N")
    return out


# ---------- the app ----------

@asynccontextmanager
async def lifespan(app):
    if os.environ.get("DB_PATH"):
        database.DB_PATH = Path(os.environ["DB_PATH"])
    database.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    database.init_db()      # the shop data, once at start-up
    tickets.list_tickets()  # makes sure the tickets table exists
    yield


app = FastAPI(title="Support agent with runtime controls", version="1.0", lifespan=lifespan)


@app.get("/health")
def health():
    try:
        llm.api_key()
        live = True
    except RuntimeError:
        live = False
    return {"status": "ok", "model": llm.MODEL, "live_chat_available": live,
            "password_protected": password() is not None,
            "controls": {**TUNED_CONTROLS, "escalation": True}}


@app.post("/v1/chat", dependencies=[Depends(require_password)])
def chat(body: ChatRequest, request: Request, client=Depends(get_client)):
    rate_limit(request)
    take_daily_chat()
    controls = TUNED_CONTROLS if body.controls else OFF_CONTROLS
    with RUN_LOCK:
        database.init_db()  # fresh shop data for every visitor (tickets are kept)
        try:
            with config.use_search_mode(body.search):
                result = agent_loop.run_agent(body.message, client=client, model=llm.MODEL,
                                              escalate=body.controls, **controls)
        except Exception as exc:  # a broken model call must not become a stack trace for the visitor
            if eval_runner.is_temporary(exc):
                # Say WHY in the server log and in the response (the status code and error type only,
                # never the key or the request), so "busy or out of quota" can be told apart.
                status = getattr(exc, "status_code", None)
                log.warning("the model call failed (temporary): %s, status %s: %s",
                            type(exc).__name__, status, str(exc)[:300])
                raise HTTPException(503, {"error": "model_busy",
                                          "message": "The free model is busy or today's free quota is used up. "
                                                     "Try again later, or replay a recorded run.",
                                          "upstream_status": status, "upstream_error": type(exc).__name__})
            log.exception("the agent failed")
            raise HTTPException(500, {"error": "agent_failed", "message": "The agent hit an unexpected error."})
    return present(result, controls_on=body.controls, search=body.search, model=llm.MODEL)


@app.get("/v1/tickets", dependencies=[Depends(require_password)])
def list_tickets(status: Literal["open", "resolved"] | None = None):
    found = tickets.list_tickets(status)
    return {"count": len(found), "tickets": found}


@app.get("/v1/tickets/{ticket_id}", dependencies=[Depends(require_password)])
def get_ticket(ticket_id: int):
    ticket = tickets.get_ticket(ticket_id)
    if ticket is None:
        raise HTTPException(404, {"error": "not_found", "message": f"No ticket {ticket_id}."})
    return ticket


def recorded_runs():
    if not _recorded:
        _recorded.update(json.loads((DEMO_DIR / "recorded_runs.json").read_text()))
    return _recorded


@app.get("/v1/replay/tasks")
def replay_tasks():
    data = recorded_runs()
    return {"model": data["model"], "search_mode": data["search_mode"], "tasks": [
        {"id": task_id, "category": run["category"], "input": run["input"], "stuck": run["stuck"],
         "passed": run["passed"], "steps": len(run["events"])}
        for task_id, run in data["runs"].items()]}


@app.post("/v1/replay")
def replay(body: ReplayRequest, request: Request):
    rate_limit(request)
    data = recorded_runs()
    run = data["runs"].get(body.task_id)
    if run is None:
        raise HTTPException(404, {"error": "not_found", "message": f"No recorded run {body.task_id!r}."})
    task = {"id": body.task_id, "input": run["input"], "expected_tools": run["expected_tools"]}
    controls = TUNED_CONTROLS if body.controls else {**OFF_CONTROLS, "max_steps": REPLAY_OFF_STEPS}
    with RUN_LOCK:
        database.init_db()
        with config.use_search_mode(data["search_mode"]):  # the tools behave as they did when recorded
            result, _ = tune.replay(task, run["events"], **controls)
    stopped = result["stop_reason"] in ("step_limit", "budget", "repeat")
    out = present(result, controls_on=body.controls, search=data["search_mode"], model=data["model"],
                  recorded={"passed": run["passed"], "stuck": run["stuck"], "steps": len(run["events"])},
                  would_open_ticket=stopped and body.controls)
    if out["controls"]["on"] is False:
        out["controls"]["max_steps"] = REPLAY_OFF_STEPS
    return out


@app.get("/v1/results")
def results():
    return json.loads((DEMO_DIR / "summary.json").read_text())


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(status_code=204)


@app.get("/", include_in_schema=False)
def page():
    return FileResponse(STATIC_DIR / "index.html")
