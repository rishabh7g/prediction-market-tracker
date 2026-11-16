"""Daily data collector syncing Kalshi implied prices and CoinGecko spot prices."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from app.clients.coingecko import CoinGeckoClient
from app.clients.kalshi import KalshiClient
from app.config import CURATED_WATCHLIST, Settings, WatchlistEntry
from app.db import Database
from app.pricing import (
    BucketQuote,
    compute_implied_price,
    quote_from_candlestick,
    quote_from_market,
)

logger = logging.getLogger(__name__)


def _date_str_to_unix_start(date_str: str) -> int:
    dt = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


def _is_market_active(market: dict[str, Any]) -> bool:
    status = str(market.get("status", "")).lower()
    return status in {"active", "open", "initialized"}


def _sync_price_bucket_event(
    entry: WatchlistEntry,
    event_ticker: str,
    event_markets: list[dict[str, Any]],
    kalshi: KalshiClient,
    spot_now: float | None,
    spot_by_date: dict[str, float],
    start_ts: int,
    now_ts: int,
    today_str: str,
    db: Database,
    settings: Settings,
) -> int:
    """Sync one price-bucket event's metadata, daily candlesticks, and today's snapshot."""
    is_active = any(_is_market_active(m) for m in event_markets)
    first = event_markets[0]
    db.upsert_market(
        {
            "event_ticker": event_ticker,
            "series_ticker": entry.series_ticker,
            "title": first.get("title") or event_ticker,
            "topic": entry.topic,
            "source": "kalshi",
            "market_type": entry.market_type,
            "status": "active" if is_active else "settled",
            "close_time": first.get("close_time"),
            "result_value": None,
        }
    )

    # 1. Fetch daily candlesticks from start_date_utc onward for each bucket
    candles_by_date: dict[str, list[BucketQuote]] = {}
    ts_by_date: dict[str, int] = {}

    for m in event_markets:
        ticker = m.get("ticker")
        if not ticker:
            continue
        candles = kalshi.get_daily_candlesticks(
            entry.series_ticker, ticker, start_ts=start_ts, end_ts=now_ts
        )
        for c in candles:
            end_ts = c.get("end_period_ts")
            if not end_ts:
                continue
            date_str = datetime.fromtimestamp(end_ts, tz=timezone.utc).strftime(
                "%Y-%m-%d"
            )
            candles_by_date.setdefault(date_str, []).append(
                quote_from_candlestick(m, c)
            )
            ts_by_date[date_str] = max(ts_by_date.get(date_str, 0), int(end_ts))

    written = 0
    for date_str, quotes in sorted(candles_by_date.items()):
        res = compute_implied_price(
            quotes,
            low_liq_volume_threshold=settings.low_liquidity_volume_threshold,
            wide_spread_threshold=settings.wide_spread_threshold,
        )
        if res is None:
            continue
        db.upsert_snapshot(
            {
                "date_str": date_str,
                "ts": ts_by_date[date_str],
                "source": "kalshi",
                "topic": entry.topic,
                "event_ticker": event_ticker,
                "implied_value": res.implied_value,
                "actual_value": spot_by_date.get(date_str),
                "volume": res.total_volume,
                "avg_spread": res.avg_spread,
                "low_liquidity": res.low_liquidity,
                "raw_prob_sum": res.raw_prob_sum,
            }
        )
        written += 1

    # 2. Also record/refresh today's live snapshot so day-1 data is immediately visible
    if is_active:
        live_quotes = [quote_from_market(m) for m in event_markets]
        live_res = compute_implied_price(
            live_quotes,
            low_liq_volume_threshold=settings.low_liquidity_volume_threshold,
            wide_spread_threshold=settings.wide_spread_threshold,
        )
        if live_res is not None:
            db.upsert_snapshot(
                {
                    "date_str": today_str,
                    "ts": now_ts,
                    "source": "kalshi",
                    "topic": entry.topic,
                    "event_ticker": event_ticker,
                    "implied_value": live_res.implied_value,
                    "actual_value": spot_now if spot_now is not None else spot_by_date.get(today_str),
                    "volume": live_res.total_volume,
                    "avg_spread": live_res.avg_spread,
                    "low_liquidity": live_res.low_liquidity,
                    "raw_prob_sum": live_res.raw_prob_sum,
                }
            )
            written += 1

    return written


def run_daily_collection(db: Database, settings: Settings) -> dict[str, Any]:
    """Run one full daily sync across the curated watchlist."""
    start_date_str = db.get_or_set_start_date(settings.start_date_utc)
    start_ts = _date_str_to_unix_start(start_date_str)
    now_dt = datetime.now(timezone.utc)
    now_ts = int(now_dt.timestamp())
    today_str = now_dt.strftime("%Y-%m-%d")
    days_since_start = max(1, (now_ts - start_ts) // 86400 + 2)

    kalshi = KalshiClient(settings.kalshi_api_base_url)
    coingecko = CoinGeckoClient(settings.coingecko_api_key)

    events_synced = 0
    snapshots_written = 0
    already_tracked = {m["event_ticker"] for m in db.list_markets()}

    try:
        for entry in CURATED_WATCHLIST:
            markets = kalshi.list_series_markets(entry.series_ticker)
            by_event: dict[str, list[dict[str, Any]]] = {}
            for m in markets:
                ev = m.get("event_ticker")
                if not ev:
                    continue
                if entry.event_ticker and ev != entry.event_ticker:
                    continue
                by_event.setdefault(ev, []).append(m)

            # Spot price feed (if configured for this topic)
            spot_now: float | None = None
            spot_by_date: dict[str, float] = {}
            if entry.spot_asset:
                spot_now = coingecko.get_spot_price(entry.spot_asset)
                spot_by_date = coingecko.get_daily_prices(
                    entry.spot_asset, days=days_since_start
                )

            for ev_ticker, ev_markets in by_event.items():
                is_active = any(_is_market_active(m) for m in ev_markets)
                if not is_active and ev_ticker not in already_tracked:
                    # Skip old already-settled events not tracked from start_date
                    continue

                written = _sync_price_bucket_event(
                    entry=entry,
                    event_ticker=ev_ticker,
                    event_markets=ev_markets,
                    kalshi=kalshi,
                    spot_now=spot_now,
                    spot_by_date=spot_by_date,
                    start_ts=start_ts,
                    now_ts=now_ts,
                    today_str=today_str,
                    db=db,
                    settings=settings,
                )
                events_synced += 1
                snapshots_written += written

        db.record_collector_run(
            status="ok",
            events_synced=events_synced,
            snapshots_written=snapshots_written,
            message=f"Synced from {start_date_str} onward",
        )
        return {
            "status": "ok",
            "events_synced": events_synced,
            "snapshots_written": snapshots_written,
            "start_date_utc": start_date_str,
        }
    except Exception as exc:
        logger.exception("Collector run failed")
        db.record_collector_run(
            status="error",
            events_synced=events_synced,
            snapshots_written=snapshots_written,
            message=str(exc),
        )
        return {
            "status": "error",
            "events_synced": events_synced,
            "snapshots_written": snapshots_written,
            "message": str(exc),
        }
    finally:
        kalshi.close()
        coingecko.close()
