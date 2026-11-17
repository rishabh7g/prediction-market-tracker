"""Frankfurter API client for daily forex reference rates (no API key required)."""

from __future__ import annotations

import httpx


class FrankfurterClient:
    """Fetches latest and historical daily forex rates from api.frankfurter.dev."""

    BASE_URL = "https://api.frankfurter.dev/v1"

    def __init__(self, timeout: float = 15.0) -> None:
        self._client = httpx.Client(
            base_url=self.BASE_URL,
            timeout=timeout,
            follow_redirects=True,
            headers={
                "Accept": "application/json",
                "User-Agent": "prediction-market-tracker/1.0",
            },
        )

    def close(self) -> None:
        self._client.close()

    def get_latest_rate(self, base: str = "AUD", symbol: str = "INR") -> float | None:
        """Return the latest available daily rate for base -> symbol."""
        resp = self._client.get("/latest", params={"base": base, "symbols": symbol})
        resp.raise_for_status()
        rates = resp.json().get("rates", {})
        val = rates.get(symbol)
        return float(val) if val is not None else None
