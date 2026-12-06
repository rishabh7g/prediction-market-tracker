"""Application configuration and curated watchlist."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - optional outside Docker/venv
    def load_dotenv(*_args, **_kwargs) -> bool:
        return False

load_dotenv()


@dataclass(frozen=True)
class WatchlistEntry:
    """A curated prediction-market series or event to track."""

    series_ticker: str
    topic: str
    market_type: str  # "price_buckets" or "binary"
    spot_asset: str | None = None
    event_ticker: str | None = None  # Optional: pin a single event instead of all open events


@dataclass(frozen=True)
class CrossRateEntry:
    """A derived cross-rate market computed from two Kalshi FX series (leg1 * leg2)."""

    event_ticker: str
    title: str
    topic: str
    leg1_series: str  # e.g. KXAUDUSDAD
    leg2_series: str  # e.g. KXUSDINRAD
    base_currency: str  # e.g. AUD
    quote_currency: str  # e.g. INR


@dataclass(frozen=True)
class RollingSeriesEntry:
    """A rolling daily/weekly Kalshi series tracked under one continuous event_ticker."""

    event_ticker: str
    title: str
    topic: str
    series_candidates: tuple[str, ...]
    spot_source: str  # "yahoo" or "frankfurter"
    spot_symbol: str  # e.g. "CL=F" or "USD/INR"


@dataclass(frozen=True)
class Settings:
    """Runtime settings loaded from environment variables."""

    coingecko_api_key: str
    gemini_api_key: str
    gemini_model: str
    gemini_interval_days: int  # Run every N days (0 = disabled)
    gemini_cron_hour: int
    gemini_cron_minute: int
    kalshi_api_base_url: str
    collector_cron_hour: int
    collector_cron_minute: int
    database_path: Path
    app_host: str
    app_port: int
    start_date_utc: str
    static_export_dir: Path | None = None
    git_auto_push: bool = False
    git_remote: str = "origin"
    git_branch: str = "main"
    low_liquidity_volume_threshold: float = 5000.0
    wide_spread_threshold: float = 0.05


def get_settings() -> Settings:
    """Return application settings from environment variables."""
    today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return Settings(
        coingecko_api_key=os.getenv("COINGECKO_API_KEY", "").strip(),
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-flash-latest").strip(),
        gemini_interval_days=int(os.getenv("GEMINI_INTERVAL_DAYS", "4")),
        gemini_cron_hour=int(os.getenv("GEMINI_CRON_HOUR", "0")),
        gemini_cron_minute=int(os.getenv("GEMINI_CRON_MINUTE", "15")),
        kalshi_api_base_url=os.getenv(
            "KALSHI_API_BASE_URL",
            "https://api.elections.kalshi.com/trade-api/v2",
        ).rstrip("/"),
        collector_cron_hour=int(os.getenv("COLLECTOR_CRON_HOUR", "0")),
        collector_cron_minute=int(os.getenv("COLLECTOR_CRON_MINUTE", "5")),
        database_path=Path(os.getenv("DATABASE_PATH", "./data/tracker.db")),
        app_host=os.getenv("APP_HOST", "0.0.0.0"),
        app_port=int(os.getenv("APP_PORT", "8000")),
        start_date_utc=os.getenv("TRACKER_START_DATE", today_utc),
        static_export_dir=(
            Path(os.getenv("STATIC_EXPORT_DIR", "").strip())
            if os.getenv("STATIC_EXPORT_DIR", "").strip()
            else None
        ),
        git_auto_push=os.getenv("GIT_AUTO_PUSH", "false").strip().lower()
        in {"1", "true", "yes"},
        git_remote=os.getenv("GIT_REMOTE", "origin").strip() or "origin",
        git_branch=os.getenv("GIT_BRANCH", "main").strip() or "main",
    )


# Initial curated watchlist (expandable by adding entries here).
CURATED_WATCHLIST: list[WatchlistEntry] = [
    WatchlistEntry(
        series_ticker="KXETHY",
        topic="ETH",
        market_type="price_buckets",
        spot_asset="ethereum",
    ),
]

CURATED_CROSS_RATES: list[CrossRateEntry] = [
    CrossRateEntry(
        event_ticker="KALSHI-AUDINR-DAILY",
        title="AUD to INR Exchange Rate (AUD/USD × USD/INR)",
        topic="AUD/INR",
        leg1_series="KXAUDUSDAD",
        leg2_series="KXUSDINRAD",
        base_currency="AUD",
        quote_currency="INR",
    ),
]

CURATED_ROLLING_SERIES: list[RollingSeriesEntry] = [
    RollingSeriesEntry(
        event_ticker="KALSHI-WTI-DAILY",
        title="WTI Crude Oil ($/bbl)",
        topic="WTI Oil",
        series_candidates=("KXWTI", "KXWTIW"),
        spot_source="yahoo",
        spot_symbol="CL=F",
    ),
]


def get_configured_topics() -> set[str]:
    """Return the set of market topics currently enabled in curated config."""
    return (
        {e.topic for e in CURATED_WATCHLIST}
        | {e.topic for e in CURATED_CROSS_RATES}
        | {e.topic for e in CURATED_ROLLING_SERIES}
    )
