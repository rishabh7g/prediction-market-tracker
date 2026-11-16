"""Unit tests for accuracy scorecard and Brier score calculations."""

from app.metrics import (
    compute_aggregate_scorecard,
    compute_brier_score,
    compute_market_scorecard,
)


def test_brier_score():
    assert compute_brier_score(1.0, 1.0) == 0.0
    assert compute_brier_score(0.5, 1.0) == 0.25
    assert compute_brier_score(0.8, 1.0) == 0.04


def test_market_and_aggregate_scorecard():
    market = {
        "event_ticker": "KXETHY-27JAN0100",
        "series_ticker": "KXETHY",
        "title": "ETH price on Jan 1, 2027?",
        "topic": "ETH",
        "status": "active",
        "close_time": "2027-01-01T05:00:00Z",
        "result_value": None,
        "market_type": "price_buckets",
    }
    snapshots = [
        {"date_str": "2026-12-02", "implied_value": 2000.0, "actual_value": 1800.0},
        {"date_str": "2026-12-25", "implied_value": 1950.0, "actual_value": 1900.0},
        {"date_str": "2026-12-31", "implied_value": 1910.0, "actual_value": 1900.0},
    ]
    sc = compute_market_scorecard(market, snapshots)
    assert sc["latest_diff"] == 10.0
    assert sc["checkpoints"]["30d"]["diff"] == 200.0
    assert sc["checkpoints"]["7d"]["diff"] == 50.0
    assert sc["checkpoints"]["1d"]["diff"] == 10.0
    assert sc["mae"] == round((200.0 + 50.0 + 10.0) / 3, 2)

    aggs = compute_aggregate_scorecard([sc])
    assert len(aggs) == 1
    assert aggs[0]["topic"] == "ETH"
    assert aggs[0]["markets_tracked"] == 1
