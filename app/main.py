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
from app.metrics import compute_aggregate_scorecard, compute_market_scorecard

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


def _run_sync_locked() -> dict[str, Any]:
    if not _sync_lock.acquire(blocking=False):
        return {"status": "busy", "message": "Sync already in progress"}
    try:
        return run_daily_collection(db, settings)
    finally:
        _sync_lock.release()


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
    )
    if settings.gemini_frequency == "daily":
        scheduler.add_job(
            lambda: run_weekly_insights(db, settings),
            trigger=CronTrigger(
                hour=settings.gemini_cron_hour,
                minute=settings.gemini_cron_minute,
                timezone="UTC",
            ),
            id="gemini_insights",
            replace_existing=True,
        )
        logger.info(
            "Scheduled daily Gemini insights at %02d:%02d UTC",
            settings.gemini_cron_hour,
            settings.gemini_cron_minute,
        )
    elif settings.gemini_frequency == "weekly":
        scheduler.add_job(
            lambda: run_weekly_insights(db, settings),
            trigger=CronTrigger(
                day_of_week=settings.gemini_day_of_week,
                hour=settings.gemini_cron_hour,
                minute=settings.gemini_cron_minute,
                timezone="UTC",
            ),
            id="gemini_insights",
            replace_existing=True,
        )
        logger.info(
            "Scheduled weekly Gemini insights (%s %02d:%02d UTC)",
            settings.gemini_day_of_week,
            settings.gemini_cron_hour,
            settings.gemini_cron_minute,
        )

    scheduler.start()
    logger.info(
        "Scheduled daily collector at %02d:%02d UTC",
        settings.collector_cron_hour,
        settings.collector_cron_minute,
    )

    if not db.list_markets():
        threading.Thread(target=_run_sync_locked, daemon=True).start()
    elif settings.gemini_api_key and settings.gemini_frequency != "off":
        threading.Thread(
            target=lambda: run_weekly_insights(db, settings), daemon=True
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
    return {
        "status": "ok",
        "start_date_utc": db.get_or_set_start_date(settings.start_date_utc),
        "latest_run": db.get_latest_run(),
    }


@app.get("/api/markets")
def list_markets() -> dict[str, Any]:
    return {"markets": db.list_markets()}


@app.get("/api/markets/{event_ticker}/snapshots")
def get_market_snapshots(event_ticker: str) -> dict[str, Any]:
    market = db.get_market(event_ticker)
    if not market:
        raise HTTPException(status_code=404, detail="Market not found")
    snapshots = db.get_snapshots(event_ticker)
    signals = db.get_latest_signals(market["topic"])
    weekly_insight = db.get_latest_weekly_insight(event_ticker)
    return {
        "market": market,
        "snapshots": snapshots,
        "signals": signals,
        "weekly_insight": weekly_insight,
    }


@app.get("/api/scorecard")
def get_scorecard() -> dict[str, Any]:
    markets = db.list_markets()
    per_market = [
        compute_market_scorecard(m, db.get_snapshots(m["event_ticker"]))
        for m in markets
    ]
    aggregates = compute_aggregate_scorecard(per_market)
    return {
        "aggregates": aggregates,
        "markets": per_market,
    }


@app.post("/api/sync")
def trigger_sync() -> dict[str, Any]:
    return _run_sync_locked()


@app.post("/api/insights/weekly")
def trigger_weekly_insights() -> dict[str, Any]:
    return run_weekly_insights(db, settings, force=True)
