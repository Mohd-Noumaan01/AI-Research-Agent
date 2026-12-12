import llm
import search
import cancellation
import os
import io
import csv
import time
import threading
import secrets
import logging
import config
import runs
from typing import Optional, Literal, Dict, Any
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query, BackgroundTasks, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, Response, JSONResponse

from database import (
    init_db,
    page_topics,
    review_topic,
    update_brief,
    get_topics,
    update_status,
    get_topic_trace,
    get_topic_by_id,
)
from processing import run_research, register_step_callback
from briefs import content_handoff
from brief_refresh import refresh_analysis
from scheduler import start_scheduler, stop_scheduler, catch_up_if_missed, schedule_info

# Step names in strict order
STEP_NAMES = [
    "Searching sources",
    "Fetching pages",
    "Tracing primary sources",
    "Checking duplicates",
    "Summarizing",
    "Saving records",
]

run_lock = threading.Lock()
logger = logging.getLogger(__name__)

# Live snapshot; persisted on progress updates and completion.
progress: Dict[str, Any] = {
    "state": "idle",
    "run_id": None,
    "finished_at": None,
    "running": False,
    "step": 0,
    "error": None,
    "detail": "Ready to research",
    "counts": {
        "sources_checked": 0,
        "sources_total": 11,
        "articles_found": 0,
        "duplicates_skipped": 0,
        "records_saved": 0,
        "needs_verification": 0,
    },
    "started_at": None,
    "active_sources": [],
}


def update_progress_state(
    step: Optional[int] = None,
    detail: Optional[str] = None,
    counts_update: Optional[Dict[str, Any]] = None,
    active_source: Optional[str] = None,
) -> None:
    """Callback to update progress step and metrics from pipeline."""
    if not progress["running"]:
        return
    if step is not None:
        progress["step"] = step
    if detail is not None:
        progress["detail"] = detail
    if counts_update:
        for k, v in counts_update.items():
            progress["counts"][k] = v
    if active_source and active_source not in progress["active_sources"]:
        progress["active_sources"].append(active_source)
    if progress.get("run_id"):
        runs.save(progress)


# Register callback with processing module
register_step_callback(update_progress_state)


def begin_run(max_topics=10, trigger_name="manual", brief=""):
    with run_lock:
        if progress["running"]:
            return {"status": "already_running", "run_id": progress.get("run_id")}
        if trigger_name == "manual" and progress.get("finished_at") and time.time() - progress["finished_at"] < config.RUN_COOLDOWN:
            raise HTTPException(status_code=429, detail="Please wait before starting another run", headers={"Retry-After": str(config.RUN_COOLDOWN)})
        cancellation.reset()
        progress.update(cancel_requested=False, running=True, state="running", run_id=runs.new_id(),
                        step=0, error=None, detail="Searching approved sources?",
                        started_at=time.time(), finished_at=None, active_sources=[],
                        max_topics=max_topics, brief=brief.strip(), trigger_name=trigger_name,
                        result=None, counts={"sources_checked": 0, "sources_total": 11, "articles_found": 0,
                                "duplicates_skipped": 0, "records_saved": 0, "needs_verification": 0})
        try:
            runs.save(progress, trigger_name)
        except Exception:
            progress.update(running=False, state="failed")
            raise
        return {"status": "started", "run_id": progress["run_id"]}


def execute_pipeline(max_topics: int = 10) -> None:
    """Capture item failures and infrastructure failures as durable run outcomes."""
    try:
        result = run_research(max_topics=max_topics, run_id=progress.get("run_id"), brief=progress.get("brief", ""))
        cancellation.check()
        progress["result"] = result
        failures = result.get("failed", 0) + result.get("search_failures", 0)
        if failures:
            state = "partial" if result.get("saved", 0) else "failed"
            progress["error"] = f"{result.get('failed', 0)} articles failed; {result.get('search_failures', 0)} searches failed."
        else:
            state = "completed"
        progress["state"] = state
        empty_detail = "No new topics saved."
        if not result.get("found"):
            empty_detail += " Discovery returned no candidates."
        else:
            empty_detail += f" {result.get('skipped', 0)} already saved, {result.get('duplicates', 0)} duplicate titles, {result.get('rejected', 0)} rejected."
        progress["detail"] = (empty_detail if not result.get("saved") and not failures
                              else f"Run {state}: {result.get('saved', 0)} topics saved.")
    except cancellation.ResearchCancelled:
        progress.update(state="cancelled", error=None, detail="Research cancelled. Previously saved topics are retained.")
    except Exception as exc:
        logger.exception("Research run failed")
        progress.update(state="failed", error=str(exc), detail="Research run failed; inspect the error and retry.")
    finally:
        with run_lock:
            progress.update(running=False, finished_at=time.time())
            if progress.get("state") != "cancelled":
                progress["step"] = len(STEP_NAMES)
            if progress.get("run_id"):
                try:
                    runs.save(progress)
                except Exception:
                    logger.exception("Could not persist final run outcome")
                    progress.update(state="failed", error="Could not persist the run outcome. Check database connectivity.")


# 1. Initialize SQLite database and background scheduler when the FastAPI app starts
@asynccontextmanager
async def lifespan(app: FastAPI):
    runs.acquire_worker()
    try:
        init_db()
        runs.init_runs()
        runs.recover_interrupted()
        previous = runs.history(1)
        if previous:
            progress.update(previous[0])
        if config.SCHEDULER_ENABLED:
            start_scheduler()
            if config.CATCH_UP_ENABLED:
                catch_up_if_missed()
        yield
    finally:
        stop_scheduler()
        runs.release_worker()


app = FastAPI(title="AI Research Agent API", lifespan=lifespan)

# 2. Add CORS middleware to allow all origins (for local development)
app.add_middleware(
    CORSMiddleware,
    allow_origins=config.ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

@app.middleware("http")
async def protect_api(request: Request, call_next):
    path = request.url.path
    protected = path.startswith(("/api/", "/topics", "/export", "/run", "/ready", "/docs", "/redoc", "/openapi.json"))
    if protected and request.method != "OPTIONS":
        origin = request.headers.get("origin")
        if request.method != "GET" and origin and origin not in config.ALLOWED_ORIGINS:
            return JSONResponse({"detail": "Origin is not allowed"}, status_code=403)
        if config.API_TOKEN:
            provided = request.headers.get("authorization", "")
            if not secrets.compare_digest(provided, "Bearer " + config.API_TOKEN):
                return JSONResponse({"detail": "Access key required"}, status_code=401)
        elif request.client and request.client.host not in {"127.0.0.1", "::1", "localhost", "testclient"}:
            return JSONResponse({"detail": "Local mode accepts loopback clients only"}, status_code=403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    if protected:
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/research/runs")
def list_runs(limit: int = Query(default=20, ge=1, le=100)):
    return runs.history(limit)


@app.get("/api/schedule")
def get_schedule():
    return schedule_info()


@app.get("/ready")
def readiness():
    try:
        with runs.cursor() as cur:
            cur.execute("SELECT 1")
        search_ready = (search.TAVILY_API_KEY or "").strip() not in {"", "your_tavily_key_here"}
        missing = []
        if not (llm.OPENROUTER_API_KEY or "").strip():
            missing.append("OPENROUTER_API_KEY")
        if not (llm.OPENROUTER_MODEL.strip() or llm.FREE_MODEL_CASCADE):
            missing.append("OPENROUTER_MODEL")
        if not search_ready:
            message = "Search key required. Set TAVILY_API_KEY in .env and restart the agent."
        elif missing:
            message = "Search available. Summaries will use source extracts. For model analysis, set " + " and ".join(missing) + " in .env and restart."
        else:
            message = "Ready to research."
        return {"status": "ready", "search_configured": search_ready, "message": message}
    except Exception:
        return JSONResponse({"status": "unavailable"}, status_code=503)


# ---------------------------------------------------------------------------
# NOTE: The dashboard frontend (in static/index.html) will call these endpoints
# to trigger research runs, display topics, filter by status, and approve/reject.
# ---------------------------------------------------------------------------


# Progress endpoint
@app.post("/api/research/cancel")
def cancel_research(run_id: str = Query(min_length=1)):
    with run_lock:
        if run_id != progress.get("run_id"):
            raise HTTPException(409, "The active run has changed. Refresh the progress panel.")
        if not progress["running"]:
            return {"status": "already_finished", "run_id": run_id}
        cancellation.request()
        progress["cancel_requested"] = True
        runs.save(progress)
        return {"status": "cancelling", "run_id": run_id}


@app.get("/api/research/progress")
def get_research_progress():
    """Returns the current progress of the research run."""
    return {
        "cancel_requested": progress.get("cancel_requested", False),
        "state": progress.get("state", "idle"),
        "run_id": progress.get("run_id"),
        "finished_at": progress.get("finished_at"),
        "result": progress.get("result"),
        "running": progress["running"],
        "step": progress["step"],
        "error": progress["error"],
        "steps": STEP_NAMES,
        "detail": progress.get("detail", ""),
        "counts": progress.get("counts", {
            "sources_checked": 0,
            "sources_total": 11,
            "articles_found": 0,
            "duplicates_skipped": 0,
            "records_saved": 0,
            "needs_verification": 0,
        }),
        "started_at": progress.get("started_at"),
        "active_sources": progress.get("active_sources", []),
    }


# Trigger research endpoint
@app.post("/api/research/run")
def trigger_research_run(background_tasks: BackgroundTasks, max_topics: int = Query(default=10, ge=1, le=config.MAX_TOPICS), brief: str = Query(default="", max_length=300)):
    """Triggers research in the background and returns status immediately."""
    outcome = begin_run(max_topics, brief=brief)
    if outcome["status"] == "started":
        background_tasks.add_task(execute_pipeline, max_topics)
    return outcome


# Backward-compatible alias for existing callers
@app.post("/run")
def run_research_endpoint(background_tasks: BackgroundTasks, max_topics: int = Query(default=10, ge=1, le=config.MAX_TOPICS), brief: str = Query(default="", max_length=300)):
    """Legacy route supporting background execution with live progress."""
    return trigger_research_run(background_tasks=background_tasks, max_topics=max_topics, brief=brief)


# Endpoint to fetch topics from database, optionally filtered by status
@app.get("/topics")
def get_topics_endpoint(status: Optional[str] = Query(default=None)):
    """Returns all topics, or filters by status if provided."""
    return get_topics(status=status)


@app.get("/api/topics")
def paginated_topics(status: Optional[str] = None, q: str = Query(default="", max_length=200),
                     source: str = Query(default="", max_length=100), since: Optional[str] = None,
                     until: Optional[str] = None, page: int = Query(default=1, ge=1),
                     page_size: int = Query(default=20, ge=1, le=100), run_id: Optional[str] = None):
    from database import VALID_STATUSES
    from datetime import date
    if status and status not in VALID_STATUSES + ["Pending", "All"]:
        raise HTTPException(422, "Invalid status filter")
    try:
        for value in (since, until):
            if value:
                date.fromisoformat(value)
        if since and until and since > until:
            raise ValueError()
    except ValueError:
        raise HTTPException(422, "Invalid publication date range")
    return page_topics(status, q, source, since, until, page, page_size, run_id)


@app.post("/topics/{topic_id}/approve")
def approve_topic(topic_id: int):
    result = review_topic(topic_id, "Approved")
    if not result:
        raise HTTPException(404, "Topic not found")
    return result


@app.post("/topics/{topic_id}/reject")
def reject_topic(topic_id: int):
    result = review_topic(topic_id, "Rejected")
    if not result:
        raise HTTPException(404, "Topic not found")
    return result


@app.post("/topics/{topic_id}/undo")
def undo_review(topic_id: int, event_id: int = Query(ge=1)):
    try:
        result = review_topic(topic_id, undo_event=event_id)
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    if not result:
        raise HTTPException(404, "Topic not found")
    return result


# Endpoint to export topics in JSON or downloadable CSV format for content agent
@app.get("/api/topics/{topic_id}/brief")
def get_content_brief(topic_id: int):
    topic = get_topic_by_id(topic_id)
    if not topic:
        raise HTTPException(404, "Topic not found")
    return {"topic_id": topic_id, "content_brief": content_handoff(topic)}


@app.post("/api/topics/{topic_id}/brief/refresh")
def refresh_content_brief(topic_id: int):
    if not run_lock.acquire(blocking=False):
        raise HTTPException(409, "Another operation is in progress; try again shortly")
    try:
        if progress["running"]:
            raise HTTPException(409, "Wait for the current research run to finish")
        topic = get_topic_by_id(topic_id)
        if not topic:
            raise HTTPException(404, "Topic not found")
        try:
            changes = refresh_analysis(topic)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        try:
            update_brief(topic, changes)
        except ValueError as exc:
            raise HTTPException(409, str(exc))
        return {"topic_id": topic_id, "status": changes["status"],
                "content_brief": content_handoff({**topic, **changes, "evidence_status": None})}
    finally:
        run_lock.release()


@app.get("/export")
def export_topics(
    status: Optional[str] = Query(default="Approved"),
    format: Literal["json", "csv"] = Query(default="json"),
):
    """Exports topics with content agent fields only, in JSON or downloadable CSV format."""
    EXPORT_FIELDS = [
        "title",
        "published_date",
        "summary",
        "key_points",
        "primary_source_name",
        "primary_source_url",
        "secondary_source_name",
        "secondary_source_url",
        "status",
        "confidence",
        "confidence_reason",
        "evidence_status",
        "review_decision",
        "evidence",
        "content_brief",
    ]

    all_topics = get_topics(status=status)
    export_data = []
    for topic in all_topics:
        row = {field: topic.get(field) for field in EXPORT_FIELDS}
        row["review_decision"] = topic["status"] if topic["status"] in {"Approved", "Rejected"} else "Pending"
        row["content_brief"] = content_handoff(topic)
        export_data.append(row)

    if format == "csv":
        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=EXPORT_FIELDS)
        writer.writeheader()
        # Prevent spreadsheet applications from executing source-controlled formulas.
        for row in export_data:
            writer.writerow({k: ("'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")) else v) for k, v in row.items()})
        csv_content = output.getvalue()
        output.close()

        return Response(
            content=csv_content,
            media_type="text/csv",
            headers={
                "Content-Disposition": 'attachment; filename="research_export.csv"'
            },
        )

    return export_data


# Endpoint to fetch action trace for a topic
@app.get("/api/research/{topic_id}/trace")
def get_topic_action_trace(topic_id: int):
    """Returns the agent action trace steps for a specific topic, ordered by execution."""
    topic = get_topic_by_id(topic_id)
    if not topic:
        raise HTTPException(status_code=404, detail=f"Topic with ID {topic_id} not found")

    steps = get_topic_trace(topic_id)

    return {
        "topic_id": topic_id,
        "title": topic.get("title"),
        "confidence": topic.get("confidence", "medium"),
        "confidence_reason": topic.get("confidence_reason"),
        "trace_available": bool(steps),
        "trace_message": None if steps else (
            "Trace unavailable: no execution steps were recorded for this topic. "
            "Its stored status and confidence cannot be audited from an execution trace."
        ),
        "steps": steps,
    }


# Health check endpoint
@app.get("/health")
def health_check():
    """Simple health check endpoint returning status ok."""
    return {"status": "ok", "auth_required": bool(config.API_TOKEN)}


# Serve static assets folder
if (config.ROOT / "static").exists():
    app.mount("/static", StaticFiles(directory=str(config.ROOT / "static")), name="static")


# Serve the dashboard home page (static/index.html)
@app.get("/")
def serve_index():
    """Serves static/index.html. Does not crash if index.html is currently empty."""
    index_path = config.ROOT / "static" / "index.html"
    if os.path.exists(index_path):
        return FileResponse(index_path)
    return {"status": "ok", "message": "static/index.html not found"}


# Allows running directly via 'python main.py'
if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
