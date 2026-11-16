"""Unit tests for implied price normalization and liquidity flagging."""

from app.pricing import BucketQuote, compute_implied_price, quote_from_market


def test_implied_price_normalizes_buckets_and_tails():
    buckets = [
        BucketQuote("less", None, 1000.0, 0.10, 0.01, 10000.0),
        BucketQuote("between", 1000.0, 1249.99, 0.20, 0.01, 10000.0),
        BucketQuote("between", 1250.0, 1499.99, 0.40, 0.01, 10000.0),
        BucketQuote("greater", 1500.0, None, 0.10, 0.01, 10000.0),
    ]
    # Raw prob sum = 0.80 -> normalized weights: 0.125, 0.25, 0.50, 0.125
    # Inferred step = 249.99; midpoints: 875.005, 1124.995, 1374.995, 1624.995
    res = compute_implied_price(buckets)
    assert res is not None
    assert res.raw_prob_sum == 0.8
    assert res.total_volume == 40000.0
    assert res.low_liquidity is False
    assert 1260.0 < res.implied_value < 1300.0


def test_low_liquidity_flagged_on_low_volume():
    buckets = [
        BucketQuote("between", 1500.0, 1750.0, 0.50, 0.01, 500.0),
        BucketQuote("between", 1750.0, 2000.0, 0.50, 0.01, 500.0),
    ]
    res = compute_implied_price(buckets, low_liq_volume_threshold=5000.0)
    assert res is not None
    assert res.low_liquidity is True
    assert res.implied_value == 1750.0


def test_quote_from_market_parses_dollars_fields():
    m = {
        "strike_type": "between",
        "floor_strike": 1750,
        "cap_strike": 1999.99,
        "yes_bid_dollars": "0.2900",
        "yes_ask_dollars": "0.3100",
        "volume_fp": "12345.67",
    }
    q = quote_from_market(m)
    assert q.prob == 0.30
    assert round(q.spread, 4) == 0.02
    assert q.volume == 12345.67


def test_implied_price_from_threshold_ladder():
    # Cumulative P(X > K) ladder: step = 0.01
    # S(0.66) = 0.90 -> 0.10 below 0.66 (mid 0.655)
    # S(0.67) = 0.50 -> 0.40 in [0.66, 0.67] (mid 0.665)
    # S(0.68) = 0.10 -> 0.40 in [0.67, 0.68] (mid 0.675)
    #                    0.10 above 0.68 (mid 0.685)
    buckets = [
        BucketQuote("greater", 0.66, None, 0.90, 0.01, 2000.0),
        BucketQuote("greater", 0.67, None, 0.50, 0.01, 2000.0),
        BucketQuote("greater", 0.68, None, 0.10, 0.01, 2000.0),
    ]
    res = compute_implied_price(buckets)
    assert res is not None
    assert res.implied_value == 0.67
    assert res.low_liquidity is False
