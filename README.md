# Prediction Market Tracker

Tracks Kalshi prediction-market implied prices against actual spot prices on a daily schedule, built for lightweight local or Raspberry Pi hosting.

## Features (v1)
* **Daily Data Collector:** Runs automatically once per day via APScheduler (and on demand via **Sync Now**) starting from the first run date onward.
* **Implied Price Engine:** Converts Kalshi range-bucket odds (`KXETHY`) into a normalized expected price with probability-weighted bid-ask spread and low-liquidity flagging.
* **Spot Reality Feed:** Pulls ETH/USD spot prices from CoinGecko using your Demo API key.
* **SQLite Storage:** Normalized `markets`, `snapshots`, and `collector_runs` tables in `./data/tracker.db`.
* **Dashboard & Scorecard:** Predicted vs. Reality chart, volume/liquidity indicators, and per-market + aggregate accuracy metrics (MAE, MAPE, 30d/7d/1d checkpoints).

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Add your COINGECKO_API_KEY in .env
```

## Run Locally / on Raspberry Pi

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Then open `http://localhost:8000` (or `http://<raspberry-pi-ip>:8000`) in your browser.

## Run Tests

```bash
pytest
```
