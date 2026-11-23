"""Yahoo Finance chart API client for commodity/futures spot prices (no API key required)."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

import httpx

logger = logging.getLogger(__name__)


class YahooFinanceClient:
    """Fetches latest and daily close prices from Yahoo Finance's public chart endpoint."""

    BASE_URL = "https://query1.finance.yahoo.com/v8/finance/chart"

    def __init__(self, timeout: float = 15.0) -> None:
        self._client = httpx.Client(
            base_url=self.BASE_URL,
            timeout=timeout,
            follow_redirects=True,
            headers={
                "Accept": "application/json",
                "User-Agent": "Mozilla/5.0 (compatible; prediction-market-tracker/1.0)",
            },
        )

    def close(self) -> None:
        self._client.close()

    def get_spot_price(self, symbol: str = "CL=F") -> float | None:
        """Return the latest regular market price for a Yahoo Finance symbol."""
        try:
            resp = self._client.get(f"/{symbol}", params={"range": "5d", "interval": "1d"})
            resp.raise_for_status()
            results = resp.json().get("chart", {}).get("result") or []
            if not results:
                return None
            price = results[0].get("meta", {}).get("regularMarketPrice")
            return float(price) if price is not None else None
        except Exception:
            logger.warning("Failed fetching Yahoo Finance spot for %s", symbol, exc_info=True)
            return None

    def get_daily_prices(self, symbol: str = "CL=F", days: int = 30) -> dict[str, float]:
        """Return {YYYY-MM-DD: close_price} in UTC for the requested day window."""
        try:
            resp = self._client.get(
                f"/{symbol}", params={"range": f"{max(5, days)}d", "interval": "1d"}
            )
            resp.raise_for_status()
            results = resp.json().get("chart", {}).get("result") or []
            if not results:
                return {}
            res0 = results[0]
            timestamps = res0.get("timestamp") or []
            closes = (res0.get("indicators", {}).get("quote") or [{}])[0].get("close") or []
            by_date: dict[str, float] = {}
            for ts, val in zip(timestamps, closes):
                if ts is None or val is None:
                    continue
                date_str = datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%d")
                by_date[date_str] = float(val)
            return by_date
        except Exception:
            logger.warning("Failed fetching Yahoo Finance history for %s", symbol, exc_info=True)
            return {}
