"""FastAPI server, daily APScheduler collector, and dashboard API."""

from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.collector import run_daily_collection, run_weekly_insights
from app.config import Settings, get_settings
from app.db import Database
from app.exporter import (
    build_health_payload,
    build_market_snapshots_payload,
    build_markets_payload,
    build_scorecard_payload,
    export_static_site,
    git_commit_and_push,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"

settings: Settings = get_settings()
db = Database(settings.database_path)
scheduler = BackgroundScheduler(timezone="UTC")
_sync_lock = threading.Lock()


def _maybe_export_and_push() -> None:
    if not settings.static_export_dir:
        return
    try:
        export_static_site(db, settings, settings.static_export_dir)
        if settings.git_auto_push:
            git_commit_and_push(
                repo_dir=Path.cwd(),
                target_path=settings.static_export_dir.resolve(),
                remote=settings.git_remote,
                branch=settings.git_branch,
            )
    except Exception:
        logger.exception("Static export/push failed")


def _run_sync_locked() -> dict[str, Any]:
    if not _sync_lock.acquire(blocking=False):
        return {"status": "busy", "message": "Sync already in progress"}
    try:
        result = run_daily_collection(db, settings)
        _maybe_export_and_push()
        return result
    finally:
        _sync_lock.release()


def _run_insights_locked(*, force: bool = False) -> dict[str, Any]:
    result = run_weekly_insights(db, settings, force=force)
    _maybe_export_and_push()
    return result


@asynccontextmanager
async def lifespan(_app: FastAPI):
    scheduler.add_job(
        _run_sync_locked,
        trigger=CronTrigger(
            hour=settings.collector_cron_hour,
            minute=settings.collector_cron_minute,
            timezone="UTC",
        ),
        id="daily_kalshi_sync",
        replace_existing=True,
        misfire_grace_time=None,
        coalesce=True,
    )
    if settings.gemini_interval_days > 0:
        scheduler.add_job(
            _run_insights_locked,
            trigger=CronTrigger(
                hour=settings.gemini_cron_hour,
                minute=settings.gemini_cron_minute,
                timezone="UTC",
            ),
            id="gemini_insights",
            replace_existing=True,
            misfire_grace_time=None,
            coalesce=True,
        )
        logger.info(
            "Scheduled Gemini insights check at %02d:%02d UTC (every %d days)",
            settings.gemini_cron_hour,
            settings.gemini_cron_minute,
            settings.gemini_interval_days,
        )

    scheduler.start()
    logger.info(
        "Scheduled daily collector at %02d:%02d UTC",
        settings.collector_cron_hour,
        settings.collector_cron_minute,
    )

    if not db.list_markets():
        threading.Thread(target=_run_sync_locked, daemon=True).start()
    elif settings.gemini_api_key and settings.gemini_interval_days > 0:
        threading.Thread(
            target=_run_insights_locked, daemon=True
        ).start()

    try:
        yield
    finally:
        scheduler.shutdown(wait=False)


app = FastAPI(title="Prediction Market Tracker", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/sw.js")
def service_worker() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "sw.js",
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/"},
    )


@app.get("/api/health")
def health() -> dict[str, Any]:
    return build_health_payload(db, settings)


@app.get("/api/markets")
def list_markets() -> dict[str, Any]:
    return build_markets_payload(db)


@app.get("/api/markets/{event_ticker}/snapshots")
def get_market_snapshots(event_ticker: str) -> dict[str, Any]:
    payload = build_market_snapshots_payload(db, event_ticker)
    if payload is None:
        raise HTTPException(status_code=404, detail="Market not found")
    return payload


@app.get("/api/scorecard")
def get_scorecard() -> dict[str, Any]:
    return build_scorecard_payload(db)


@app.post("/api/sync")
def trigger_sync() -> dict[str, Any]:
    return _run_sync_locked()


@app.post("/api/insights/weekly")
def trigger_weekly_insights() -> dict[str, Any]:
    return _run_insights_locked(force=True)
