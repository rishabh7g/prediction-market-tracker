"""Unit tests for static JSON and GitHub Pages site exporter."""

import json
import tempfile
import unittest
from pathlib import Path

from app.config import Settings
from app.db import Database
from app.exporter import export_static_site


def _test_settings(db_path: Path) -> Settings:
    return Settings(
        coingecko_api_key="",
        gemini_api_key="",
        gemini_model="gemini-flash-latest",
        gemini_interval_days=0,
        gemini_cron_hour=0,
        gemini_cron_minute=15,
        kalshi_api_base_url="https://api.elections.kalshi.com/trade-api/v2",
        collector_cron_hour=0,
        collector_cron_minute=5,
        database_path=db_path,
        app_host="127.0.0.1",
        app_port=8000,
        start_date_utc="2026-11-16",
    )


class TestExporter(unittest.TestCase):
    def test_export_static_site_writes_expected_json_and_assets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db = Database(tmp_path / "tracker.db")
            settings = _test_settings(tmp_path / "tracker.db")

            db.upsert_market(
                {
                    "event_ticker": "KXETHY-27JAN0100",
                    "series_ticker": "KXETHY",
                    "title": "ETH price on Jan 1, 2027?",
                    "topic": "ETH",
                    "market_type": "price_buckets",
                    "status": "active",
                    "close_time": "2027-01-01T05:00:00Z",
                    "result_value": None,
                }
            )
            db.upsert_snapshot(
                {
                    "event_ticker": "KXETHY-27JAN0100",
                    "date_str": "2026-12-06",
                    "ts": "2026-12-06T00:05:00+00:00",
                    "topic": "ETH",
                    "implied_value": 3200.0,
                    "actual_value": 3100.0,
                    "avg_spread": 0.02,
                    "volume": 12000.0,
                    "low_liquidity": False,
                    "raw_prob_sum": 1.0,
                }
            )
            db.record_collector_run(
                status="ok",
                events_synced=1,
                snapshots_written=1,
                message="Test run",
            )

            out_dir = tmp_path / "docs"
            written = export_static_site(db, settings, out_dir)
            self.assertGreaterEqual(len(written), 4)

            self.assertTrue((out_dir / ".nojekyll").exists())
            html = (out_dir / "index.html").read_text(encoding="utf-8")
            self.assertIn('name="tracker-static-mode" content="true"', html)
            self.assertIn('href="./styles.css"', html)
            self.assertNotIn('href="/static/', html)

            manifest = json.loads(
                (out_dir / "manifest.webmanifest").read_text(encoding="utf-8")
            )
            self.assertEqual(manifest["start_url"], "./")
            self.assertEqual(manifest["scope"], "./")

            health = json.loads(
                (out_dir / "data" / "health.json").read_text(encoding="utf-8")
            )
            self.assertEqual(health["status"], "ok")
            self.assertEqual(health["latest_run"]["events_synced"], 1)

            markets = json.loads(
                (out_dir / "data" / "markets.json").read_text(encoding="utf-8")
            )
            self.assertEqual(len(markets["markets"]), 1)
            self.assertEqual(
                markets["markets"][0]["event_ticker"], "KXETHY-27JAN0100"
            )

            snap_payload = json.loads(
                (
                    out_dir / "data" / "markets" / "KXETHY-27JAN0100.json"
                ).read_text(encoding="utf-8")
            )
            self.assertEqual(len(snap_payload["snapshots"]), 1)
            self.assertEqual(snap_payload["snapshots"][0]["implied_value"], 3200.0)

            scorecard = json.loads(
                (out_dir / "data" / "scorecard.json").read_text(encoding="utf-8")
            )
            self.assertEqual(len(scorecard["markets"]), 1)
            self.assertEqual(scorecard["aggregates"][0]["topic"], "ETH")


if __name__ == "__main__":
    unittest.main()
