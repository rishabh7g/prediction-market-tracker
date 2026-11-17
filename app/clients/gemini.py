"""Lightweight Gemini REST client for weekly plain-English market insights."""

from __future__ import annotations

import json
import re
from typing import Any

import httpx


class GeminiClient:
    """Calls Gemini generateContent with Google Search grounding once a week."""

    BASE_URL = "https://generativelanguage.googleapis.com/v1beta"

    def __init__(self, api_key: str, model: str = "gemini-flash-latest", timeout: float = 30.0) -> None:
        self.api_key = api_key
        self.model = model
        self._client = httpx.Client(
            base_url=self.BASE_URL,
            timeout=timeout,
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": api_key,
            },
        )

    def close(self) -> None:
        self._client.close()

    def generate_weekly_insight(
        self,
        topic: str,
        market_title: str,
        snapshots: list[dict[str, Any]],
        signals: list[dict[str, Any]],
        top_buckets: list[str],
    ) -> dict[str, str] | None:
        """Ask Gemini for a 2-part plain-English weekly summary (catalyst + distribution)."""
        if not self.api_key:
            return None

        recent = snapshots[-7:]
        snap_lines = [
            f"- {s['date_str']}: Kalshi={s.get('implied_value')}, Actual={s.get('actual_value')}"
            for s in recent
        ]
        sig_lines = [
            f"- {sig['label']}: {sig['reading_text']} ({sig['impact_text']})"
            for sig in signals
        ]

        prompt = (
            f"You are writing a plain-English weekly summary for a non-technical user tracking {topic} ({market_title}).\n"
            "Recent daily Predicted vs. Actual values:\n"
            + ("\n".join(snap_lines) or "- No snapshots yet")
            + "\n\nSupporting macro/market signals:\n"
            + ("\n".join(sig_lines) or "- None")
            + "\n\nTop Kalshi probability buckets:\n"
            + ("\n".join(top_buckets) or "- Not available")
            + "\n\nUse Google Search to check any major real-world catalyst this week if there is a notable gap or move.\n"
            "Respond ONLY with valid JSON containing two keys:\n"
            '  "catalyst": One plain-English sentence (max 28 words) explaining why Kalshi and reality agree or differ this week.\n'
            '  "distribution": One plain-English sentence (max 28 words) explaining where most Kalshi traders are placing their bets.\n'
            "Avoid financial jargon, tickers, or percentages unless needed."
        )

        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "tools": [{"google_search": {}}],
            "generationConfig": {"temperature": 0.3},
        }

        resp = self._client.post(
            f"/models/{self.model}:generateContent",
            json=payload,
        )
        resp.raise_for_status()
        data = resp.json()

        text = ""
        for cand in data.get("candidates", []):
            for part in cand.get("content", {}).get("parts", []):
                if "text" in part:
                    text += part["text"]

        return _parse_insight_json(text)


def _parse_insight_json(text: str) -> dict[str, str] | None:
    cleaned = text.strip()
    match = re.search(r"\{.*\}", cleaned, re.DOTALL)
    if not match:
        return None
    try:
        parsed = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    catalyst = str(parsed.get("catalyst", "")).strip()
    distribution = str(parsed.get("distribution", "")).strip()
    if not catalyst and not distribution:
        return None
    return {
        "catalyst": catalyst or "Market sentiment is tracking recent spot moves.",
        "distribution": distribution or "Predictions are spread around the current price range.",
    }
