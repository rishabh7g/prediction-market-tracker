"""Daily data collector syncing Kalshi implied prices and CoinGecko spot prices."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from app.clients.coingecko import CoinGeckoClient
from app.clients.frankfurter import FrankfurterClient
from app.clients.gemini import GeminiClient
from app.clients.kalshi import KalshiClient
from app.clients.yahoo import YahooFinanceClient
from app.config import (
    CURATED_CROSS_RATES,
    CURATED_ROLLING_SERIES,
    CURATED_WATCHLIST,
    CrossRateEntry,
    RollingSeriesEntry,
    Settings,
    WatchlistEntry,
)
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


def _parse_close_ts(market: dict[str, Any]) -> float:
    raw = market.get("close_time") or ""
    if not raw:
        return float("inf")
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return float("inf")


def _format_event_period(market: dict[str, Any]) -> str:
    raw = market.get("close_time") or ""
    if not raw:
        return ""
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00")).astimezone(timezone.utc)
        return dt.strftime("%b %Y")
    except ValueError:
        return ""


def _pick_nearest_active_event(
    markets: list[dict[str, Any]],
) -> tuple[str | None, list[dict[str, Any]]]:
    """Group active markets by event_ticker and return the soonest-closing event."""
    by_event: dict[str, list[dict[str, Any]]] = {}
    for m in markets:
        ev = m.get("event_ticker")
        if ev and _is_market_active(m):
            by_event.setdefault(ev, []).append(m)
    if not by_event:
        return None, []
    nearest_ev = min(
        by_event.keys(),
        key=lambda ev: min(_parse_close_ts(m) for m in by_event[ev]),
    )
    return nearest_ev, by_event[nearest_ev]


def _pick_latest_active_event(
    markets: list[dict[str, Any]],
) -> tuple[str | None, list[dict[str, Any]]]:
    """Group active markets by event_ticker and return the latest-closing event."""
    by_event: dict[str, list[dict[str, Any]]] = {}
    for m in markets:
        ev = m.get("event_ticker")
        if ev and _is_market_active(m):
            by_event.setdefault(ev, []).append(m)
    if not by_event:
        return None, []
    latest_ev = max(
        by_event.keys(),
        key=lambda ev: max(_parse_close_ts(m) for m in by_event[ev]),
    )
    return latest_ev, by_event[latest_ev]


def _sync_cross_rate_pair(
    cross: CrossRateEntry,
    kalshi: KalshiClient,
    frankfurter: FrankfurterClient,
    now_ts: int,
    today_str: str,
    db: Database,
    settings: Settings,
) -> int:
    """Compute implied leg1 * leg2 cross rate and pair with Frankfurter spot rate."""
    leg1_all = kalshi.list_series_markets(cross.leg1_series)
    leg2_all = kalshi.list_series_markets(cross.leg2_series)
    ev1, leg1_mkts = _pick_latest_active_event(leg1_all)
    ev2, leg2_mkts = _pick_latest_active_event(leg2_all)

    if not leg1_mkts or not leg2_mkts:
        logger.info("No active events for cross pair %s (%s, %s)", cross.event_ticker, ev1, ev2)
        return 0

    db.upsert_market(
        {
            "event_ticker": cross.event_ticker,
            "series_ticker": f"{cross.leg1_series}*{cross.leg2_series}",
            "title": cross.title,
            "topic": cross.topic,
            "source": "kalshi",
            "market_type": "price_buckets",
            "status": "active",
            "close_time": leg1_mkts[0].get("close_time") or leg2_mkts[0].get("close_time"),
            "result_value": None,
        }
    )

    res1 = compute_implied_price(
        [quote_from_market(m) for m in leg1_mkts],
        low_liq_volume_threshold=settings.low_liquidity_volume_threshold,
        wide_spread_threshold=settings.wide_spread_threshold,
    )
    res2 = compute_implied_price(
        [quote_from_market(m) for m in leg2_mkts],
        low_liq_volume_threshold=settings.low_liquidity_volume_threshold,
        wide_spread_threshold=settings.wide_spread_threshold,
    )
    if res1 is None or res2 is None:
        return 0

    actual_rate = frankfurter.get_latest_rate(cross.base_currency, cross.quote_currency)
    implied_cross = round(res1.implied_value * res2.implied_value, 4)

    db.upsert_snapshot(
        {
            "date_str": today_str,
            "ts": now_ts,
            "source": "kalshi",
            "topic": cross.topic,
            "event_ticker": cross.event_ticker,
            "implied_value": implied_cross,
            "actual_value": actual_rate,
            "volume": round(res1.total_volume + res2.total_volume, 2),
            "avg_spread": round(max(res1.avg_spread, res2.avg_spread), 4),
            "low_liquidity": res1.low_liquidity or res2.low_liquidity,
            "raw_prob_sum": round(min(res1.raw_prob_sum, res2.raw_prob_sum), 4),
        }
    )
    return 1


def _sync_rolling_series(
    entry: RollingSeriesEntry,
    kalshi: KalshiClient,
    frankfurter: FrankfurterClient,
    yahoo: YahooFinanceClient,
    now_ts: int,
    today_str: str,
    db: Database,
    settings: Settings,
) -> int:
    """Sync the nearest active event from a rolling daily/weekly series into one continuous ticker."""
    chosen_series = entry.series_candidates[0]
    ev_markets: list[dict[str, Any]] = []
    for series in entry.series_candidates:
        _, mkts = _pick_nearest_active_event(kalshi.list_series_markets(series))
        if mkts:
            chosen_series = series
            ev_markets = mkts
            break

    db.upsert_market(
        {
            "event_ticker": entry.event_ticker,
            "series_ticker": chosen_series,
            "title": entry.title,
            "topic": entry.topic,
            "source": "kalshi",
            "market_type": "price_buckets",
            "status": "active" if ev_markets else "waiting",
            "close_time": ev_markets[0].get("close_time") if ev_markets else None,
            "result_value": None,
        }
    )

    if not ev_markets:
        logger.info("No active Kalshi event for rolling series %s (%s)", entry.event_ticker, entry.series_candidates)
        return 0

    res = compute_implied_price(
        [quote_from_market(m) for m in ev_markets],
        low_liq_volume_threshold=settings.low_liquidity_volume_threshold,
        wide_spread_threshold=settings.wide_spread_threshold,
    )
    if res is None:
        return 0

    actual_value: float | None = None
    if entry.spot_source == "yahoo":
        actual_value = yahoo.get_spot_price(entry.spot_symbol)
    elif entry.spot_source == "frankfurter" and "/" in entry.spot_symbol:
        base, quote = entry.spot_symbol.split("/", 1)
        actual_value = frankfurter.get_latest_rate(base, quote)

    db.upsert_snapshot(
        {
            "date_str": today_str,
            "ts": now_ts,
            "source": "kalshi",
            "topic": entry.topic,
            "event_ticker": entry.event_ticker,
            "implied_value": res.implied_value,
            "actual_value": actual_value,
            "volume": res.total_volume,
            "avg_spread": res.avg_spread,
            "low_liquidity": res.low_liquidity,
            "raw_prob_sum": res.raw_prob_sum,
        }
    )
    return 1


def _sync_indirect_signals(
    kalshi: KalshiClient,
    coingecko: CoinGeckoClient,
    frankfurter: FrankfurterClient,
    yahoo: YahooFinanceClient,
    today_str: str,
    db: Database,
    settings: Settings,
) -> None:
    """Fetch indirect macro/crypto signals from Kalshi and store plain-English cards."""
    # 1. Bitcoin Year-End Outlook (for ETH)
    try:
        _, btc_mkts = _pick_latest_active_event(kalshi.list_series_markets("KXBTCY"))
        btc_res = compute_implied_price(
            [quote_from_market(m) for m in btc_mkts],
            low_liq_volume_threshold=settings.low_liquidity_volume_threshold,
            wide_spread_threshold=settings.wide_spread_threshold,
        )
        btc_spot = coingecko.get_spot_price("bitcoin")
        if btc_res and btc_spot:
            diff_pct = (btc_res.implied_value - btc_spot) / btc_spot * 100.0
            direction = "up" if diff_pct >= 2.0 else "down" if diff_pct <= -2.0 else "neutral"
            impact = (
                "Supportive for ETH"
                if direction == "up"
                else "Headwind for ETH" if direction == "down" else "Neutral for ETH"
            )
            diff_label = "flat vs. today" if abs(diff_pct) < 0.5 else f"{diff_pct:+.1f}% vs. today"
            db.upsert_signal(
                {
                    "topic": "ETH",
                    "signal_key": "btc_outlook",
                    "date_str": today_str,
                    "label": "Bitcoin Outlook · Year-End",
                    "reading_text": f"${btc_res.implied_value:,.0f} ({diff_label})",
                    "impact_text": impact,
                    "impact_direction": direction,
                    "raw_value": btc_res.implied_value,
                }
            )
    except Exception:
        logger.warning("Failed syncing KXBTCY signal", exc_info=True)

    # 2. Fed Rate Decision (shared by ETH & AUD/INR)
    try:
        _, fed_mkts = _pick_nearest_active_event(kalshi.list_series_markets("KXFEDDECISION"))
        if fed_mkts:
            period_lbl = _format_event_period(fed_mkts[0])
            fed_label = f"Fed Rate Outlook · {period_lbl}" if period_lbl else "Fed Rate Outlook"
            cut_p = sum(
                (quote_from_market(m).prob or 0.0)
                for m in fed_mkts
                if "-C" in str(m.get("ticker", ""))
            )
            hike_p = sum(
                (quote_from_market(m).prob or 0.0)
                for m in fed_mkts
                if "-H2" in str(m.get("ticker", ""))
            )
            hold_p = sum(
                (quote_from_market(m).prob or 0.0)
                for m in fed_mkts
                if str(m.get("ticker", "")).endswith("-H0")
            )
            total = cut_p + hike_p + hold_p
            if total > 0:
                cut_pct = round(cut_p / total * 100)
                hold_pct = round(hold_p / total * 100)
                hike_pct = max(0, 100 - cut_pct - hold_pct)
                reading = (
                    f"{cut_pct}% chance of a cut"
                    if cut_pct >= hike_pct and cut_pct >= 20
                    else f"{hike_pct}% hike · {hold_pct}% hold"
                )
                eth_dir = "up" if cut_pct >= 40 else "down" if hike_pct >= 30 else "neutral"
                eth_imp = (
                    "Supportive for ETH"
                    if eth_dir == "up"
                    else "Headwind for ETH" if eth_dir == "down" else "Neutral for ETH"
                )
                fx_dir = "up" if cut_pct >= 40 else "down" if hike_pct >= 30 else "neutral"
                fx_imp = (
                    "Tends to lift AUD/INR"
                    if fx_dir == "up"
                    else "Pressures AUD/INR" if fx_dir == "down" else "Neutral for AUD/INR"
                )
                usdinr_dir = "down" if cut_pct >= 40 else "up" if hike_pct >= 30 else "neutral"
                usdinr_imp = (
                    "Cuts ease USD/INR"
                    if usdinr_dir == "down"
                    else "Hikes lift USD/INR" if usdinr_dir == "up" else "Neutral for USD/INR"
                )
                oil_imp = (
                    "Rate cuts support oil demand"
                    if eth_dir == "up"
                    else "High rates cool oil demand" if eth_dir == "down" else "Steady demand outlook"
                )
                for topic, imp, d_dir in (
                    ("ETH", eth_imp, eth_dir),
                    ("AUD/INR", fx_imp, fx_dir),
                    ("USD/INR", usdinr_imp, usdinr_dir),
                    ("WTI Oil", oil_imp, eth_dir),
                ):
                    db.upsert_signal(
                        {
                            "topic": topic,
                            "signal_key": "fed_decision",
                            "date_str": today_str,
                            "label": fed_label,
                            "reading_text": reading,
                            "impact_text": imp,
                            "impact_direction": d_dir,
                            "raw_value": float(cut_pct),
                        }
                    )
    except Exception:
        logger.warning("Failed syncing KXFEDDECISION signal", exc_info=True)

    # 3. US Monthly Inflation (KXCPI)
    try:
        _, cpi_mkts = _pick_nearest_active_event(kalshi.list_series_markets("KXCPI"))
        if cpi_mkts:
            period_lbl = _format_event_period(cpi_mkts[0])
            cpi_label = f"US Inflation · {period_lbl}" if period_lbl else "US Inflation"
            cpi_res = compute_implied_price([quote_from_market(m) for m in cpi_mkts])
            if cpi_res is not None:
                val = cpi_res.implied_value
                eth_dir = "up" if val <= 0.2 else "down" if val >= 0.35 else "neutral"
                eth_imp = (
                    "Cooling prices help ETH"
                    if eth_dir == "up"
                    else "Hot inflation headwind" if eth_dir == "down" else "Steady inflation"
                )
                fx_imp = (
                    "Eases Fed hike pressure"
                    if val <= 0.2
                    else "Keeps Fed pressure on" if val >= 0.35 else "Steady rate outlook"
                )
                usdinr_dir = "down" if val <= 0.2 else "up" if val >= 0.35 else "neutral"
                usdinr_imp = (
                    "Cooling CPI eases USD/INR"
                    if usdinr_dir == "down"
                    else "Hot CPI lifts USD/INR" if usdinr_dir == "up" else "Steady rate outlook"
                )
                for topic, imp, d_dir in (
                    ("ETH", eth_imp, eth_dir),
                    ("AUD/INR", fx_imp, eth_dir),
                    ("USD/INR", usdinr_imp, usdinr_dir),
                    ("WTI Oil", fx_imp, eth_dir),
                ):
                    db.upsert_signal(
                        {
                            "topic": topic,
                            "signal_key": "us_inflation",
                            "date_str": today_str,
                            "label": cpi_label,
                            "reading_text": f"{val:.2f}% monthly rise",
                            "impact_text": imp,
                            "impact_direction": d_dir,
                            "raw_value": val,
                        }
                    )
    except Exception:
        logger.warning("Failed syncing KXCPI signal", exc_info=True)

    # 4. US Crude Oil Supply (for AUD/INR & WTI Oil)
    try:
        _, oil_mkts = _pick_nearest_active_event(kalshi.list_series_markets("KXEIACRUDEW"))
        if oil_mkts:
            oil_dt = ""
            try:
                oil_dt = datetime.fromisoformat(
                    str(oil_mkts[0].get("close_time", "")).replace("Z", "+00:00")
                ).strftime("%d %b")
            except ValueError:
                pass
            oil_label = f"US Crude Supply · {oil_dt}" if oil_dt else "US Crude Supply"
            oil_res = compute_implied_price([quote_from_market(m) for m in oil_mkts])
            if oil_res is not None:
                for topic, imp in (
                    ("AUD/INR", "Higher oil can weaken INR"),
                    ("WTI Oil", "Inventory levels drive crude"),
                ):
                    db.upsert_signal(
                        {
                            "topic": topic,
                            "signal_key": "crude_oil",
                            "date_str": today_str,
                            "label": oil_label,
                            "reading_text": f"{oil_res.implied_value:.1f}M barrels",
                            "impact_text": imp,
                            "impact_direction": "neutral",
                            "raw_value": oil_res.implied_value,
                        }
                    )
    except Exception:
        logger.warning("Failed syncing KXEIACRUDEW signal", exc_info=True)

    # 5. WTI Crude Oil Outlook (combines Oil prediction with USD/INR & AUD/INR)
    try:
        _, wti_mkts = _pick_nearest_active_event(kalshi.list_series_markets("KXWTI"))
        if not wti_mkts:
            _, wti_mkts = _pick_nearest_active_event(kalshi.list_series_markets("KXWTIW"))
        wti_res = compute_implied_price(
            [quote_from_market(m) for m in wti_mkts],
            low_liq_volume_threshold=settings.low_liquidity_volume_threshold,
            wide_spread_threshold=settings.wide_spread_threshold,
        )
        wti_spot = yahoo.get_spot_price("CL=F")
        usdinr_spot = frankfurter.get_latest_rate("USD", "INR")
        if wti_res is not None:
            inr_per_bbl = (
                f" (₹{wti_res.implied_value * usdinr_spot:,.0f}/bbl)"
                if usdinr_spot
                else ""
            )
            diff_pct = (
                (wti_res.implied_value - wti_spot) / wti_spot * 100.0
                if wti_spot
                else 0.0
            )
            direction = "up" if diff_pct >= 1.0 else "down" if diff_pct <= -1.0 else "neutral"
            usdinr_imp = (
                "Higher oil pressures INR weaker"
                if direction == "up"
                else "Lower oil eases INR pressure"
                if direction == "down"
                else "Steady oil · India imports ~85% in USD"
            )
            audinr_imp = (
                "Higher oil can weaken INR"
                if direction == "up"
                else "Lower oil eases INR pressure"
                if direction == "down"
                else "Steady oil · neutral for INR"
            )
            for topic, imp in (("USD/INR", usdinr_imp), ("AUD/INR", audinr_imp)):
                db.upsert_signal(
                    {
                        "topic": topic,
                        "signal_key": "oil_outlook",
                        "date_str": today_str,
                        "label": "WTI Crude Oil · Kalshi",
                        "reading_text": f"${wti_res.implied_value:,.2f}/bbl{inr_per_bbl}",
                        "impact_text": imp,
                        "impact_direction": direction,
                        "raw_value": wti_res.implied_value,
                    }
                )
    except Exception:
        logger.warning("Failed syncing KXWTI oil_outlook signal", exc_info=True)


def run_weekly_insights(db: Database, settings: Settings, force: bool = False) -> dict[str, Any]:
    """Generate Gemini plain-English insights every N days (default: 4; 0 = disabled)."""
    if settings.gemini_interval_days <= 0:
        return {"status": "skipped", "reason": "GEMINI_INTERVAL_DAYS <= 0"}
    if not settings.gemini_api_key:
        return {"status": "skipped", "reason": "GEMINI_API_KEY not configured"}

    now_dt = datetime.now(timezone.utc)
    today_str = now_dt.strftime("%Y-%m-%d")

    kalshi = KalshiClient(settings.kalshi_api_base_url)
    gemini = GeminiClient(settings.gemini_api_key, model=settings.gemini_model)
    generated = 0

    try:
        for market in db.list_markets():
            ev = market["event_ticker"]
            snapshots = db.get_snapshots(ev)
            if not snapshots or snapshots[-1].get("low_liquidity"):
                # Do not ask Gemini to narrate thin/empty orderbook noise
                continue
            if not force:
                latest = db.get_latest_weekly_insight(ev)
                if latest and latest.get("created_at"):
                    last_dt = datetime.fromisoformat(latest["created_at"])
                    days_elapsed = (now_dt.date() - last_dt.astimezone(timezone.utc).date()).days
                    if days_elapsed < settings.gemini_interval_days:
                        continue
            signals = db.get_latest_signals(market["topic"])

            top_buckets: list[str] = []
            if market["series_ticker"] == "KXETHY":
                ev_mkts = [
                    m
                    for m in kalshi.list_series_markets("KXETHY")
                    if m.get("event_ticker") == ev
                ]
                scored = []
                for m in ev_mkts:
                    q = quote_from_market(m)
                    if q.prob is not None and q.prob > 0.03:
                        scored.append((q.prob, m.get("yes_sub_title") or m.get("ticker", "")))
                for p, label in sorted(scored, reverse=True)[:4]:
                    top_buckets.append(f"- {label}: {p * 100:.0f}% chance")

            insight = gemini.generate_weekly_insight(
                topic=market["topic"],
                market_title=market["title"],
                snapshots=snapshots,
                signals=signals,
                top_buckets=top_buckets,
            )
            if insight:
                db.upsert_weekly_insight(
                    event_ticker=ev,
                    week_str=today_str,
                    catalyst_text=insight["catalyst"],
                    distribution_text=insight["distribution"],
                )
                generated += 1

        return {"status": "ok", "date": today_str, "interval_days": settings.gemini_interval_days, "generated": generated}
    except Exception as exc:
        logger.exception("Weekly Gemini insight run failed")
        return {"status": "error", "message": str(exc)}
    finally:
        kalshi.close()
        gemini.close()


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
    frankfurter = FrankfurterClient()
    yahoo = YahooFinanceClient()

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

        for cross in CURATED_CROSS_RATES:
            written = _sync_cross_rate_pair(
                cross=cross,
                kalshi=kalshi,
                frankfurter=frankfurter,
                now_ts=now_ts,
                today_str=today_str,
                db=db,
                settings=settings,
            )
            if written:
                events_synced += 1
                snapshots_written += written

        for entry in CURATED_ROLLING_SERIES:
            written = _sync_rolling_series(
                entry=entry,
                kalshi=kalshi,
                frankfurter=frankfurter,
                yahoo=yahoo,
                now_ts=now_ts,
                today_str=today_str,
                db=db,
                settings=settings,
            )
            if written:
                events_synced += 1
                snapshots_written += written

        _sync_indirect_signals(
            kalshi=kalshi,
            coingecko=coingecko,
            frankfurter=frankfurter,
            yahoo=yahoo,
            today_str=today_str,
            db=db,
            settings=settings,
        )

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
        frankfurter.close()
        yahoo.close()
