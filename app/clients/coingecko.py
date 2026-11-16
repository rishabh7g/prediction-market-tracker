"""CoinGecko API client for actual spot prices."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import httpx


class CoinGeckoClient:
    """Fetches current and daily historical spot prices from CoinGecko."""

    BASE_URL = "https://api.coingecko.com/api/v3"

    def __init__(self, api_key: str = "", timeout: float = 15.0) -> None:
        headers = {
            "Accept": "application/json",
            "User-Agent": "prediction-market-tracker/1.0",
        }
        if api_key:
            headers["x-cg-demo-api-key"] = api_key
        self._client = httpx.Client(
            base_url=self.BASE_URL,
            timeout=timeout,
            headers=headers,
        )

    def close(self) -> None:
        self._client.close()

    def get_spot_price(self, coin_id: str = "ethereum") -> float | None:
        """Return the latest USD spot price for a CoinGecko coin ID."""
        resp = self._client.get(
            "/simple/price",
            params={"ids": coin_id, "vs_currencies": "usd"},
        )
        resp.raise_for_status()
        data: dict[str, Any] = resp.json()
        price = data.get(coin_id, {}).get("usd")
        return float(price) if price is not None else None

    def get_daily_prices(self, coin_id: str = "ethereum", days: int = 7) -> dict[str, float]:
        """Return a mapping of UTC YYYY-MM-DD -> USD price from CoinGecko market_chart."""
        resp = self._client.get(
            f"/coins/{coin_id}/market_chart",
            params={"vs_currency": "usd", "days": max(1, days), "interval": "daily"},
        )
        resp.raise_for_status()
        prices = resp.json().get("prices", [])
        by_date: dict[str, float] = {}
        for ts_ms, price in prices:
            dt = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc)
            by_date[dt.strftime("%Y-%m-%d")] = float(price)
        return by_date
