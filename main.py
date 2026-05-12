"""
Zero Human Touch Pipeline — Entry Point
FastAPI server + APScheduler that polls Jira every N minutes.
"""
import sys
import threading
from datetime import datetime

import uvicorn
from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI
from loguru import logger
from rich.console import Console
from rich.panel import Panel

import config
from pipeline.jira_client import JiraClient
from pipeline.orchestrator import Orchestrator

# ── Logging setup ──────────────────────────────────────────────────────────────
logger.remove()
logger.add(
    sys.stderr,
    format="<green>{time:HH:mm:ss}</green> | <level>{level: <8}</level> | {message}",
    colorize=True,
    level="INFO",
)
logger.add(
    "pipeline.log",
    rotation="10 MB",
    retention="7 days",
    level="DEBUG",
)

# ── Globals ────────────────────────────────────────────────────────────────────
app          = FastAPI(title="Zero Human Touch Pipeline", version="1.0.0")
orchestrator = Orchestrator()
scheduler    = BackgroundScheduler(timezone="UTC")
console      = Console()

_running_stories: set = set()
_lock = threading.Lock()


# ── Core poll function ─────────────────────────────────────────────────────────

def poll_and_run():
    """Called by APScheduler every POLL_INTERVAL_SECONDS."""
    logger.info(f"[POLL] ── Tick at {datetime.utcnow().isoformat()}Z ──")
    jira = JiraClient()

    try:
        stories = jira.search_stories()
    except Exception as exc:
        logger.error(f"[POLL] Jira search failed: {exc}")
        return

    if not stories:
        logger.info("[POLL] No new stories found")
        return

    for story in stories:
        story_key = story["key"]

        with _lock:
            if story_key in _running_stories:
                logger.info(f"[POLL] {story_key} already in flight — skipping")
                continue
            _running_stories.add(story_key)

        # Transition to In Progress immediately to prevent double-pickup
        try:
            jira.transition_issue(story_key, "In Progress")
        except Exception as exc:
            logger.warning(f"[POLL] Could not transition {story_key} to In Progress: {exc}")

        # Download requirements.md
        try:
            requirements = jira.download_requirements(story)
        except Exception as exc:
            logger.error(f"[POLL] Could not download requirements for {story_key}: {exc}")
            with _lock:
                _running_stories.discard(story_key)
            jira.fail_story(story_key, f"Could not download requirements.md: {exc}")
            continue

        if not requirements:
            logger.warning(f"[POLL] No requirements.md for {story_key}")
            with _lock:
                _running_stories.discard(story_key)
            jira.fail_story(story_key, "No requirements.md attachment found on this story.")
            continue

        logger.info(f"[POLL] Launching pipeline for {story_key} in background thread…")
        thread = threading.Thread(
            target=_run_story,
            args=(story_key, requirements, story),
            name=f"pipeline-{story_key}",
            daemon=True,
        )
        thread.start()


def _run_story(story_key: str, requirements: str, story: dict):
    try:
        orchestrator.run(story_key, requirements, story)
    except Exception as exc:
        logger.exception(f"[{story_key}] Top-level pipeline crash: {exc}")
    finally:
        with _lock:
            _running_stories.discard(story_key)


# ── FastAPI routes ─────────────────────────────────────────────────────────────

@app.get("/health")
def health():
    return {
        "status": "ok",
        "running_stories": sorted(_running_stories),
        "next_poll": str(scheduler.get_job("jira_poll").next_run_time) if scheduler.running else None,
    }


@app.get("/trigger/{story_key}")
def trigger_manual(story_key: str):
    """Manually trigger the pipeline for a specific story key (for testing)."""
    jira = JiraClient()
    try:
        story = jira.get_issue(story_key)
        requirements = jira.download_requirements(story)
        if not requirements:
            return {"status": "error", "message": "No requirements.md found"}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}

    with _lock:
        if story_key in _running_stories:
            return {"status": "already_running", "story_key": story_key}
        _running_stories.add(story_key)

    thread = threading.Thread(
        target=_run_story,
        args=(story_key, requirements, story),
        daemon=True,
    )
    thread.start()
    return {"status": "triggered", "story_key": story_key}


@app.get("/status")
def status():
    return {
        "running_stories": sorted(_running_stories),
        "jira_url": config.JIRA_BASE_URL,
        "poll_interval_seconds": config.POLL_INTERVAL_SECONDS,
        "claude_cli_available": __import__("os").path.exists(__import__("pipeline.claude_cli", fromlist=["CLAUDE_BIN"]).CLAUDE_BIN),
        "vercel_configured": bool(config.VERCEL_TOKEN),
        "github_configured": bool(config.GITHUB_TOKEN),
        "email_configured": bool(config.SMTP_USER and config.SMTP_PASSWORD),
    }


# ── Startup / shutdown ─────────────────────────────────────────────────────────

@app.on_event("startup")
def startup():
    from pipeline.claude_cli import CLAUDE_BIN
    import os as _os
    claude_ok = _os.path.exists(CLAUDE_BIN)
    console.print(Panel(
        "[bold green]ZERO HUMAN TOUCH PIPELINE[/bold green]\n"
        f"Jira:        [cyan]{config.JIRA_BASE_URL}[/cyan]\n"
        f"Poll every:  [yellow]{config.POLL_INTERVAL_SECONDS}s[/yellow]\n"
        f"Claude Code: [{'green]✅ found' if claude_ok else 'red]❌ NOT FOUND — build will fail'}[/]\n"
        f"Email:       [{'green]✅ configured' if config.SMTP_USER else 'yellow]⚠ not set (logs only)'}[/]",
        title="Pipeline Config",
        expand=False,
    ))

    if not claude_ok:
        logger.error(f"⚠️  Claude binary not found at {CLAUDE_BIN}")

    # Schedule with immediate first run
    scheduler.add_job(
        poll_and_run,
        trigger="interval",
        seconds=config.POLL_INTERVAL_SECONDS,
        id="jira_poll",
        max_instances=1,
        next_run_time=datetime.utcnow(),   # fire immediately on startup
    )
    scheduler.start()
    logger.success(f"Scheduler started — polling every {config.POLL_INTERVAL_SECONDS}s")


@app.on_event("shutdown")
def shutdown():
    if scheduler.running:
        scheduler.shutdown(wait=False)
    logger.info("Pipeline stopped")


# ── Run ────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=False, log_level="warning")
