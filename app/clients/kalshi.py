"""Kalshi public v2 market data client (no API key required)."""

from __future__ import annotations

import time
from typing import Any

import httpx


class KalshiClient:
    """Thin, rate-limit-aware client for Kalshi's public v2 endpoints."""

    def __init__(self, base_url: str, timeout: float = 15.0) -> None:
        self.base_url = base_url.rstrip("/")
        self._client = httpx.Client(
            base_url=self.base_url,
            timeout=timeout,
            headers={
                "Accept": "application/json",
                "User-Agent": "prediction-market-tracker/1.0",
            },
        )

    def close(self) -> None:
        self._client.close()

    def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """Execute a GET request with simple backoff on HTTP 429."""
        for attempt in range(4):
            resp = self._client.get(path, params=params)
            if resp.status_code == 429:
                time.sleep(1.0 * (attempt + 1))
                continue
            resp.raise_for_status()
            return resp.json()
        resp.raise_for_status()
        return {}

    def list_series_markets(self, series_ticker: str) -> list[dict[str, Any]]:
        """Fetch all live + historical markets for a series."""
        markets: list[dict[str, Any]] = []
        seen: set[str] = set()

        for endpoint in ("/markets", "/historical/markets"):
            cursor: str | None = None
            while True:
                params: dict[str, Any] = {"series_ticker": series_ticker, "limit": 200}
                if cursor:
                    params["cursor"] = cursor
                try:
                    data = self._get(endpoint, params=params)
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code == 404:
                        break
                    raise
                batch = data.get("markets", [])
                for m in batch:
                    ticker = m.get("ticker")
                    if ticker and ticker not in seen:
                        seen.add(ticker)
                        markets.append(m)
                cursor = data.get("cursor")
                if not cursor or not batch:
                    break
                time.sleep(0.05)

        return markets

    def get_daily_candlesticks(
        self,
        series_ticker: str,
        market_ticker: str,
        start_ts: int,
        end_ts: int,
    ) -> list[dict[str, Any]]:
        """Fetch daily (1440-minute) candlesticks for a single market."""
        path = f"/series/{series_ticker}/markets/{market_ticker}/candlesticks"
        params = {
            "start_ts": start_ts,
            "end_ts": end_ts,
            "period_interval": 1440,
        }
        try:
            data = self._get(path, params=params)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                return []
            raise
        time.sleep(0.04)
        return data.get("candlesticks", [])
