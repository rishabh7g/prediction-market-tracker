"""Static JSON and GitHub Pages site exporter."""

from __future__ import annotations

import argparse
import json
import logging
import shutil
import subprocess
from pathlib import Path
from typing import Any

from app.config import Settings, get_configured_topics, get_settings
from app.db import Database
from app.metrics import compute_aggregate_scorecard, compute_market_scorecard

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"


def list_active_markets(db: Database) -> list[dict[str, Any]]:
    """Return markets belonging to currently configured topics."""
    configured = get_configured_topics()
    return [m for m in db.list_markets() if m["topic"] in configured]


def build_health_payload(db: Database, settings: Settings) -> dict[str, Any]:
    """Build the /api/health JSON payload."""
    return {
        "status": "ok",
        "start_date_utc": db.get_or_set_start_date(settings.start_date_utc),
        "latest_run": db.get_latest_run(),
    }


def build_markets_payload(db: Database) -> dict[str, Any]:
    """Build the /api/markets JSON payload."""
    return {"markets": list_active_markets(db)}


def build_market_snapshots_payload(
    db: Database, event_ticker: str
) -> dict[str, Any] | None:
    """Build the /api/markets/{event_ticker}/snapshots JSON payload, or None if missing."""
    market = db.get_market(event_ticker)
    if not market or market["topic"] not in get_configured_topics():
        return None
    return {
        "market": market,
        "snapshots": db.get_snapshots(event_ticker),
        "signals": db.get_latest_signals(market["topic"]),
        "weekly_insight": db.get_latest_weekly_insight(event_ticker),
    }


def build_scorecard_payload(db: Database) -> dict[str, Any]:
    """Build the /api/scorecard JSON payload."""
    markets = list_active_markets(db)
    per_market = [
        compute_market_scorecard(m, db.get_snapshots(m["event_ticker"]))
        for m in markets
    ]
    return {
        "aggregates": compute_aggregate_scorecard(per_market),
        "markets": per_market,
    }


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=False) + "\n", encoding="utf-8")


def export_data_json(db: Database, settings: Settings, data_dir: Path) -> list[Path]:
    """Export all API-equivalent JSON files into ``data_dir``."""
    written: list[Path] = []

    health_path = data_dir / "health.json"
    _write_json(health_path, build_health_payload(db, settings))
    written.append(health_path)

    markets_payload = build_markets_payload(db)
    markets_path = data_dir / "markets.json"
    _write_json(markets_path, markets_payload)
    written.append(markets_path)

    scorecard_path = data_dir / "scorecard.json"
    _write_json(scorecard_path, build_scorecard_payload(db))
    written.append(scorecard_path)

    markets_dir = data_dir / "markets"
    markets_dir.mkdir(parents=True, exist_ok=True)
    active_tickers = set()
    for market in markets_payload["markets"]:
        ticker = market["event_ticker"]
        active_tickers.add(ticker)
        payload = build_market_snapshots_payload(db, ticker)
        if payload is not None:
            p = markets_dir / f"{ticker}.json"
            _write_json(p, payload)
            written.append(p)

    # Remove stale market JSON files for markets no longer active.
    for existing in markets_dir.glob("*.json"):
        if existing.stem not in active_tickers:
            existing.unlink()

    return written


def _transform_index_html(html: str) -> str:
    """Adapt index.html for static relative-path hosting (e.g., GitHub Pages)."""
    replacements = (
        ('href="/static/', 'href="./'),
        ('src="/static/', 'src="./'),
        ('register("/sw.js")', 'register("./sw.js")'),
        (
            '<meta name="theme-color" content="#020617" />',
            '<meta name="theme-color" content="#020617" />\n  <meta name="tracker-static-mode" content="true" />',
        ),
    )
    out = html
    for old, new in replacements:
        out = out.replace(old, new)
    return out


def _transform_sw_js(js: str) -> str:
    """Adapt service worker asset paths and cache rules for relative hosting."""
    replacements = (
        ('"/",', '"./",'),
        ('"/static/', '"./'),
        (
            'url.pathname === "/" || url.pathname.startsWith("/api/")',
            'url.pathname.endsWith("/") || url.pathname.endsWith("/index.html") || url.pathname.includes("/data/")',
        ),
    )
    out = js
    for old, new in replacements:
        out = out.replace(old, new)
    return out


def _transform_manifest(raw: str) -> str:
    """Adapt PWA manifest paths for subpath hosting on GitHub Pages."""
    data = json.loads(raw)
    data["start_url"] = "./"
    data["scope"] = "./"
    for icon in data.get("icons", []):
        src = icon.get("src", "")
        if src.startswith("/static/"):
            icon["src"] = "./" + src.removeprefix("/static/")
    return json.dumps(data, indent=2) + "\n"


def sync_static_assets(static_dir: Path, output_dir: Path) -> None:
    """Copy and adapt static frontend assets into ``output_dir``."""
    output_dir.mkdir(parents=True, exist_ok=True)
    # Disable Jekyll on GitHub Pages so files/folders are served as-is.
    (output_dir / ".nojekyll").write_text("", encoding="utf-8")

    for item in static_dir.iterdir():
        dest = output_dir / item.name
        if item.is_dir():
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(item, dest)
            continue

        if item.name == "index.html":
            dest.write_text(
                _transform_index_html(item.read_text(encoding="utf-8")),
                encoding="utf-8",
            )
        elif item.name == "sw.js":
            dest.write_text(
                _transform_sw_js(item.read_text(encoding="utf-8")),
                encoding="utf-8",
            )
        elif item.name == "manifest.webmanifest":
            dest.write_text(
                _transform_manifest(item.read_text(encoding="utf-8")),
                encoding="utf-8",
            )
        else:
            shutil.copy2(item, dest)


def export_static_site(
    db: Database,
    settings: Settings,
    output_dir: Path,
    static_dir: Path = STATIC_DIR,
) -> list[Path]:
    """Export both static frontend assets and JSON data to ``output_dir``."""
    sync_static_assets(static_dir, output_dir)
    written = export_data_json(db, settings, output_dir / "data")
    logger.info("Exported %d JSON files to %s", len(written), output_dir / "data")
    return written


def git_commit_and_push(
    repo_dir: Path,
    target_path: Path,
    remote: str = "origin",
    branch: str = "main",
    commit_message: str = "chore: update market data",
) -> dict[str, Any]:
    """Stage ``target_path``, commit if changed, and push to ``remote/branch``."""
    rel_target = (
        str(target_path.relative_to(repo_dir))
        if target_path.is_relative_to(repo_dir)
        else str(target_path)
    )

    def _run_git(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *args],
            cwd=repo_dir,
            check=True,
            capture_output=True,
            text=True,
        )

    _run_git("add", rel_target)
    status = _run_git("status", "--porcelain", "--", rel_target)
    if not status.stdout.strip():
        logger.info("No changes in %s; skipping git commit/push", rel_target)
        return {"status": "no_changes"}

    _run_git("commit", "-m", commit_message)
    _run_git("push", remote, branch)
    logger.info("Pushed %s updates to %s/%s", rel_target, remote, branch)
    return {"status": "pushed", "remote": remote, "branch": branch}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Export tracker SQLite data and static UI for GitHub Pages."
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Target directory for static site + JSON (defaults to STATIC_EXPORT_DIR or ./docs)",
    )
    parser.add_argument(
        "--push",
        action="store_true",
        help="Commit and push exported changes to git after exporting",
    )
    parser.add_argument(
        "--commit-message",
        default="chore: update market data",
        help="Git commit message when --push is used",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    settings = get_settings()
    db = Database(settings.database_path)
    output_dir = args.output_dir or settings.static_export_dir or Path("./docs")

    export_static_site(db, settings, output_dir)

    if args.push:
        git_commit_and_push(
            repo_dir=Path.cwd(),
            target_path=output_dir.resolve(),
            remote=settings.git_remote,
            branch=settings.git_branch,
            commit_message=args.commit_message,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
