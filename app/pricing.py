"""Implied price & probability normalization math for prediction-market buckets."""

from __future__ import annotations

from dataclasses import dataclass
from statistics import median
from typing import Any


@dataclass(frozen=True)
class BucketQuote:
    """Normalized representation of one price bucket at a point in time."""

    strike_type: str  # "less", "between", "greater"
    floor_strike: float | None
    cap_strike: float | None
    prob: float | None
    spread: float
    volume: float


@dataclass(frozen=True)
class ImpliedPriceResult:
    """Aggregated implied value and liquidity diagnostics across buckets."""

    implied_value: float
    raw_prob_sum: float
    total_volume: float
    avg_spread: float
    low_liquidity: bool


def parse_float(value: Any) -> float | None:
    """Safely parse Kalshi string decimals or numeric values."""
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def quote_from_market(market: dict[str, Any]) -> BucketQuote:
    """Build a BucketQuote from a live Kalshi market object."""
    bid = parse_float(market.get("yes_bid_dollars"))
    ask = parse_float(market.get("yes_ask_dollars"))
    last = parse_float(market.get("last_price_dollars"))

    if bid is not None and ask is not None:
        prob: float | None = (bid + ask) / 2.0
        spread = max(0.0, ask - bid)
    else:
        prob = last
        spread = 0.0

    return BucketQuote(
        strike_type=str(market.get("strike_type") or "between"),
        floor_strike=parse_float(market.get("floor_strike")),
        cap_strike=parse_float(market.get("cap_strike")),
        prob=prob,
        spread=spread,
        volume=parse_float(market.get("volume_fp")) or 0.0,
    )


def quote_from_candlestick(
    market: dict[str, Any], candle: dict[str, Any]
) -> BucketQuote:
    """Build a BucketQuote from a Kalshi candlestick combined with market strike metadata."""
    yes_bid = candle.get("yes_bid") or {}
    yes_ask = candle.get("yes_ask") or {}
    price_obj = candle.get("price") or {}

    bid = parse_float(yes_bid.get("close_dollars"))
    ask = parse_float(yes_ask.get("close_dollars"))
    close_p = parse_float(price_obj.get("close_dollars"))

    if bid is not None and ask is not None:
        prob: float | None = (bid + ask) / 2.0
        spread = max(0.0, ask - bid)
    else:
        prob = close_p
        spread = 0.0

    return BucketQuote(
        strike_type=str(market.get("strike_type") or "between"),
        floor_strike=parse_float(market.get("floor_strike")),
        cap_strike=parse_float(market.get("cap_strike")),
        prob=prob,
        spread=spread,
        volume=parse_float(candle.get("volume_fp")) or 0.0,
    )


def _infer_bucket_step(buckets: list[BucketQuote]) -> float:
    widths = [
        b.cap_strike - b.floor_strike
        for b in buckets
        if b.strike_type == "between"
        and b.floor_strike is not None
        and b.cap_strike is not None
        and b.cap_strike > b.floor_strike
    ]
    if not widths:
        return 250.0
    return round(median(widths), 2)


def _bucket_midpoint(bucket: BucketQuote, step: float) -> float | None:
    if bucket.strike_type == "between":
        if bucket.floor_strike is not None and bucket.cap_strike is not None:
            return (bucket.floor_strike + bucket.cap_strike) / 2.0
    elif bucket.strike_type == "less":
        if bucket.cap_strike is not None:
            return max(0.0, bucket.cap_strike - step / 2.0)
    elif bucket.strike_type == "greater":
        if bucket.floor_strike is not None:
            return bucket.floor_strike + step / 2.0
    return None


def _compute_implied_from_thresholds(
    buckets: list[BucketQuote],
    low_liq_volume_threshold: float,
    wide_spread_threshold: float,
) -> ImpliedPriceResult | None:
    """Compute implied expected value from a cumulative P(X > K_i) threshold ladder."""
    valid = sorted(
        [
            b
            for b in buckets
            if b.floor_strike is not None and b.prob is not None and b.prob >= 0
        ],
        key=lambda b: float(b.floor_strike),  # type: ignore[arg-type]
    )
    if len(valid) < 2:
        return None

    strikes = [float(b.floor_strike) for b in valid]  # type: ignore[arg-type]
    diffs = [strikes[i + 1] - strikes[i] for i in range(len(strikes) - 1) if strikes[i + 1] > strikes[i]]
    step = median(diffs) if diffs else 1.0

    # Enforce monotonic non-increasing survival probabilities S_i = P(X > K_i)
    surv: list[float] = []
    prev = 1.0
    for b in valid:
        p = min(prev, max(0.0, float(b.prob)))  # type: ignore[arg-type]
        surv.append(p)
        prev = p

    # Interval probabilities: lower tail, middle bands, upper tail
    intervals: list[tuple[float, float, float]] = []  # (midpoint, prob, spread)
    lower_prob = max(0.0, 1.0 - surv[0])
    intervals.append((strikes[0] - step / 2.0, lower_prob, valid[0].spread))

    for i in range(len(valid) - 1):
        band_prob = max(0.0, surv[i] - surv[i + 1])
        mid = (strikes[i] + strikes[i + 1]) / 2.0
        avg_sp = (valid[i].spread + valid[i + 1].spread) / 2.0
        intervals.append((mid, band_prob, avg_sp))

    upper_prob = max(0.0, surv[-1])
    intervals.append((strikes[-1] + step / 2.0, upper_prob, valid[-1].spread))

    prob_sum = sum(p for _, p, _ in intervals)
    if prob_sum <= 0:
        return None

    implied = sum(mid * (p / prob_sum) for mid, p, _ in intervals)
    avg_spread = sum(sp * (p / prob_sum) for _, p, sp in intervals)
    total_volume = sum(b.volume for b in valid)
    low_liquidity = (
        total_volume < low_liq_volume_threshold
        or avg_spread > wide_spread_threshold
    )

    return ImpliedPriceResult(
        implied_value=round(implied, 4),
        raw_prob_sum=round(prob_sum, 4),
        total_volume=round(total_volume, 2),
        avg_spread=round(avg_spread, 4),
        low_liquidity=low_liquidity,
    )


def compute_implied_price(
    buckets: list[BucketQuote],
    low_liq_volume_threshold: float = 5000.0,
    wide_spread_threshold: float = 0.05,
) -> ImpliedPriceResult | None:
    """Compute normalized expected value and liquidity indicators across buckets or thresholds."""
    if not buckets:
        return None

    if len(buckets) >= 2 and all(b.strike_type == "greater" for b in buckets):
        return _compute_implied_from_thresholds(
            buckets, low_liq_volume_threshold, wide_spread_threshold
        )

    step = _infer_bucket_step(buckets)
    valid: list[tuple[float, BucketQuote]] = []
    for b in buckets:
        if b.prob is None or b.prob < 0:
            continue
        mid = _bucket_midpoint(b, step)
        if mid is not None:
            valid.append((mid, b))

    raw_prob_sum = sum(b.prob for _, b in valid if b.prob is not None)
    if raw_prob_sum <= 0:
        return None

    implied = 0.0
    avg_spread = 0.0
    total_volume = 0.0
    for mid, b in valid:
        assert b.prob is not None
        weight = b.prob / raw_prob_sum
        implied += mid * weight
        avg_spread += b.spread * weight
        total_volume += b.volume

    low_liquidity = (
        total_volume < low_liq_volume_threshold
        or avg_spread > wide_spread_threshold
    )

    return ImpliedPriceResult(
        implied_value=round(implied, 4),
        raw_prob_sum=round(raw_prob_sum, 4),
        total_volume=round(total_volume, 2),
        avg_spread=round(avg_spread, 4),
        low_liquidity=low_liquidity,
    )
