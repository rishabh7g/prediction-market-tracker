"""Accuracy scorecard calculations (checkpoint errors, MAE/MAPE, Brier score)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any


def _parse_iso_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def compute_brier_score(predicted_prob: float, outcome: float) -> float:
    """Compute Brier score (0.00 = perfect, 0.25 = 50/50 coin flip)."""
    return round((predicted_prob - outcome) ** 2, 4)


def _nearest_snapshot_for_date(
    snapshots: list[dict[str, Any]], target_date: str
) -> dict[str, Any] | None:
    """Return the snapshot matching target_date, or the closest one within +/-1 day."""
    by_date = {s["date_str"]: s for s in snapshots if s.get("implied_value") is not None}
    if target_date in by_date:
        return by_date[target_date]
    target_dt = datetime.strptime(target_date, "%Y-%m-%d")
    for delta in (-1, 1):
        candidate = (target_dt + timedelta(days=delta)).strftime("%Y-%m-%d")
        if candidate in by_date:
            return by_date[candidate]
    return None


def compute_market_scorecard(
    market: dict[str, Any], snapshots: list[dict[str, Any]]
) -> dict[str, Any]:
    """Compute per-market accuracy metrics and 30d/7d/1d checkpoint comparisons."""
    valid_snaps = [
        s
        for s in snapshots
        if s.get("implied_value") is not None and s.get("actual_value") is not None
    ]

    latest_snap = snapshots[-1] if snapshots else None
    latest_implied = latest_snap.get("implied_value") if latest_snap else None
    latest_actual = latest_snap.get("actual_value") if latest_snap else None

    latest_diff = None
    latest_pct_diff = None
    if latest_implied is not None and latest_actual is not None and latest_actual != 0:
        latest_diff = round(latest_implied - latest_actual, 2)
        latest_pct_diff = round((latest_diff / latest_actual) * 100.0, 2)

    mae = None
    mape = None
    if valid_snaps:
        abs_errs = [abs(s["implied_value"] - s["actual_value"]) for s in valid_snaps]
        pct_errs = [
            abs(s["implied_value"] - s["actual_value"]) / s["actual_value"] * 100.0
            for s in valid_snaps
            if s["actual_value"]
        ]
        mae = round(sum(abs_errs) / len(abs_errs), 2)
        if pct_errs:
            mape = round(sum(pct_errs) / len(pct_errs), 2)

    # Checkpoint comparisons (30d, 7d, 1d before close_time)
    checkpoints: dict[str, dict[str, Any] | None] = {"30d": None, "7d": None, "1d": None}
    close_dt = _parse_iso_dt(market.get("close_time"))
    reference_actual = market.get("result_value")
    if close_dt is not None:
        for days, label in ((30, "30d"), (7, "7d"), (1, "1d")):
            target_date = (close_dt.astimezone(timezone.utc) - timedelta(days=days)).strftime(
                "%Y-%m-%d"
            )
            snap = _nearest_snapshot_for_date(snapshots, target_date)
            if snap is not None:
                actual_ref = (
                    reference_actual
                    if reference_actual is not None
                    else snap.get("actual_value")
                )
                err = (
                    round(snap["implied_value"] - actual_ref, 2)
                    if actual_ref is not None
                    else None
                )
                pct_err = (
                    round((err / actual_ref) * 100.0, 2)
                    if err is not None and actual_ref
                    else None
                )
                checkpoints[label] = {
                    "date": snap["date_str"],
                    "implied_value": snap["implied_value"],
                    "actual_value": actual_ref,
                    "diff": err,
                    "pct_diff": pct_err,
                }

    brier_score = None
    if (
        market.get("market_type") == "binary"
        and market.get("result_value") is not None
        and latest_implied is not None
    ):
        brier_score = compute_brier_score(float(latest_implied), float(market["result_value"]))

    return {
        "event_ticker": market["event_ticker"],
        "series_ticker": market["series_ticker"],
        "title": market["title"],
        "topic": market["topic"],
        "status": market["status"],
        "close_time": market.get("close_time"),
        "snapshots_count": len(snapshots),
        "latest_date": latest_snap["date_str"] if latest_snap else None,
        "latest_implied": latest_implied,
        "latest_actual": latest_actual,
        "latest_diff": latest_diff,
        "latest_pct_diff": latest_pct_diff,
        "mae": mae,
        "mape": mape,
        "brier_score": brier_score,
        "checkpoints": checkpoints,
    }


def compute_aggregate_scorecard(
    market_scorecards: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Roll up accuracy metrics by (topic, source=kalshi)."""
    by_topic: dict[str, list[dict[str, Any]]] = {}
    for sc in market_scorecards:
        by_topic.setdefault(sc["topic"], []).append(sc)

    aggregates: list[dict[str, Any]] = []
    for topic, items in sorted(by_topic.items()):
        maes = [i["mae"] for i in items if i["mae"] is not None]
        mapes = [i["mape"] for i in items if i["mape"] is not None]
        briers = [i["brier_score"] for i in items if i["brier_score"] is not None]
        aggregates.append(
            {
                "topic": topic,
                "source": "kalshi",
                "markets_tracked": len(items),
                "total_snapshots": sum(i["snapshots_count"] for i in items),
                "avg_mae": round(sum(maes) / len(maes), 2) if maes else None,
                "avg_mape": round(sum(mapes) / len(mapes), 2) if mapes else None,
                "avg_brier": round(sum(briers) / len(briers), 4) if briers else None,
            }
        )
    return aggregates
