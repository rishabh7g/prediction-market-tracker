# Prediction Market Tracker: Concept & Feasibility Overview

## Summary

Building an app that reads [Kalshi](https://www.allium.so/blog/kalshi-historical-data-a-practical-guide/) data to compare predicted outcomes against real-world results over time is technically doable. The main design requirement is converting prediction-market probabilities into a single comparable line for asset prices (such as ETH and AUD/INR) while using probability accuracy scoring for binary (Yes/No) events such as elections or wars.

## 1. Does the Core Idea Work?

### What Kalshi Actually Predicts
A **prediction market** is an exchange where participants buy and sell contracts based on whether a future event will happen. Instead of publishing a single price forecast like "ETH will be $2,100," [Kalshi](https://www.allium.so/blog/kalshi-historical-data-a-practical-guide/) quotes contract prices in cents from 1¢ to 99¢ that represent **implied probability** (the market's estimated percentage chance of an outcome). A contract trading at 62¢ means traders collectively estimate roughly a 62% chance the event resolves "Yes."

Because of this structure, price-based markets are listed as Yes/No thresholds or ranges—such as [Ethereum price at the end of 2026](https://kalshi.com/markets/kxethy/eth-price-eoy-/kxethy-27jan0100), where separate price buckets (for example, $1,750–$1,999.99 or $2,000–$2,249.99) each carry their own percentage odds.

### Availability of Target Topics
* **ETH (Ethereum, a major cryptocurrency):** Kalshi runs active [Ethereum prediction markets](https://kalshi.com/category/crypto/eth) across daily, weekly, and year-end timeframes.
* **AUD to INR (Australian Dollar to Indian Rupee):** Kalshi does not list a direct AUD/INR market, but it lists [AUD/USD markets](https://kalshi.com/category/financials/foreign-exchange) and [USD/INR markets](https://kalshi.com/markets/kxusdinrad/usdinr-weekly/kxusdinrad-26nov16) in **forex** (foreign exchange, or currency trading). Multiplying those two rates (`AUD/USD × USD/INR`) produces an implied AUD/INR rate.
* **Elections, wars, and other events:** Kalshi covers politics and world events, though they require a different comparison method than asset prices because there is no continuous "real price" line before the event ends.

### Data Access & Future Sources
Both [Kalshi](https://docs.kalshi.com/getting_started/quick_start_market_data) and competing platforms such as [Polymarket](https://docs.polymarket.us/api-reference/introduction) provide free public **APIs** (Application Programming Interfaces—automated data feeds that let software fetch market prices and history directly in code without scraping web pages).

## 2. How "Predicted vs. Reality" Works

### Turning Odds into a Price Graph (ETH and AUD/INR)
To plot a single "Predicted" line over time, the app computes an **expected value** (a weighted average where each possible price is multiplied by how likely the market thinks it is):

1. **Pull historical snapshots:** Use [Kalshi's candlestick endpoint](https://docs.kalshi.com/api-reference/market/get-market-candlesticks) (**candlesticks** are standard time-boxed price summaries, such as one data point per hour or per day) to fetch the odds for each price bucket over time.
2. **Compute one implied price:** Using [Kalshi's Ethereum year-end market](https://kalshi.com/markets/kxethy/eth-price-eoy-/kxethy-27jan0100) as an example, multiply each bucket's midpoint price by its implied probability and sum the results across all buckets to get one implied price per timestamp.
3. **Multiply for AUD/INR:** Compute the implied `AUD/USD` and `USD/INR` prices at each timestamp, then multiply them (`AUD/USD × USD/INR`) to produce the implied `AUD/INR` line.
4. **Plot against reality:** Fetch the actual **spot price** (the real-time market price) of ETH and AUD/INR from a standard crypto or forex data feed and plot it on the same time-series graph.

### Measuring Whether a Prediction Was Close
* **For prices (ETH, AUD/INR):** Measure the percentage or dollar/rupee difference between the implied price and the real price at fixed checkpoints (such as 30 days out, 7 days out, and 1 day out).
* **For Yes/No events (elections, wars):** There is no continuous "real price" to plot while the event is active—only a final outcome (Yes = 100%, No = 0%). Accuracy is measured with a **Brier score** ([explained here](https://www.sanity.io/glossary/brier-score)), which calculates the squared difference between the predicted probability (0 to 1) and the actual outcome (1 if it happened, 0 if it did not). A score of `0.00` is a perfect prediction, while `0.25` is equivalent to guessing 50/50.

## 3. Expanding to Multiple Sources, Pitfalls, and App Structure

### Comparing Multiple Sources (Kalshi vs. Polymarket)
Both [Kalshi](https://docs.kalshi.com/getting_started/quick_start_market_data) and [Polymarket](https://resolvedmarkets.com/polymarket-historical-data) expose historical price series over public APIs. To plot two or three sources on the same chart, store incoming data in a **normalized data schema** (a shared, uniform format in your database with standard fields such as `timestamp`, `source`, `topic`, `implied_value`, and `actual_value`).

### Key Pitfalls to Watch Out For
* **Mismatched rules across platforms:** Different platforms may use different settlement times or reference feeds. For example, Kalshi's [USD/INR market](https://kalshi.com/markets/kxusdinrad/usdinr-weekly/kxusdinrad-26nov16) settles at 5:00 PM Eastern Time using the Pyth price feed, whereas another platform may settle at midnight UTC (Coordinated Universal Time) using another feed. Match markets by exact **target date** and **resolution rule** (the official rule that decides who wins).
* **Low liquidity (thin trading):** Some currency markets on Kalshi—such as [AUD/USD](https://kalshi.com/category/financials/foreign-exchange)—can have low trading volume (around $1,000–$3,000). When few traders participate, the **bid-ask spread** (the gap between what buyers offer and sellers ask) widens, making the midpoint less reliable. Display trading volume or flag low-volume markets on the chart.
* **Separate live and archived data:** [Kalshi moves older settled markets](https://docs.kalshi.com/getting_started/historical_data) from live endpoints to separate historical endpoints. The data collector must query both so older charts continue to load.
* **API rate limits:** Exchanges limit how many requests you can send per second ([Kalshi rate limits](https://docs.kalshi.com/getting_started/rate_limits)). Store fetched history in a local database rather than calling the API on every page load.

### Recommended 3-Part App Structure
1. **Data Collector (Background script):** Runs on a schedule (for example, once an hour) to fetch odds from prediction-market APIs and real spot prices for ETH and AUD/INR, converts them into the normalized schema, and saves them.
2. **Database:** Stores time-series points and final outcomes so charts load quickly and accuracy metrics (percentage error and Brier scores) can be calculated locally.
3. **Dashboard (User interface):** Displays the multi-line "Predicted vs. Reality" graph over time, a trading-volume indicator, and an accuracy scorecard for settled markets.

## 4. Future Enhancement: Optional Gemini AI Integration (May or May Not Implement)

### Where NOT to Use AI
Keep raw data fetching, `AUD/USD × USD/INR` multiplication, expected-value calculations, graph plotting, and Brier score math in standard code. Normal math is faster, exact, and uses zero AI credits.

### Where Gemini AI Adds Value
* **Matching markets across platforms:** Read market titles and **resolution rules** (the official criteria that decide who wins) from different sites (such as Kalshi and Polymarket) and pair equivalent questions automatically.
* **Explaining *why* a prediction changed:** Summarize relevant news headlines into a short note when a chart shows a sharp jump or drop in odds.
* **Plain-English accuracy summaries:** Turn calculated numbers (percentage error or Brier score) into readable post-event takeaways.
* **Plain-language market search:** Translate casual queries (such as "Show me markets on the Reserve Bank of Australia") into exact market **tickers** (short exchange ID codes).

### Estimated Daily Credit Consumption & Cost
The Gemini API bills by **tokens** (small chunks of text—roughly 4 characters or ¾ of an English word), charged separately for **input tokens** (text sent to Gemini) and **output tokens** (text Gemini writes back) per [Google AI Studio's pricing schedule](https://aistudio.google.com/docs/pricing).

Assuming the app tracks ~10 active topics and calls Gemini only for language tasks (~20 market-matching calls, ~30 shift/accuracy summaries, and ~10 searches per day), total usage is roughly **90,000 input tokens** and **24,000 output tokens per day** (~114,000 tokens/day).

Using [November 2026 Gemini API rates](https://favtray.com/blog/gemini-api-pricing):

| Model | Best For | Rate (per 1M tokens: In / Out) | Est. Daily Cost | Est. Monthly Cost |
| :--- | :--- | :--- | :--- | :--- |
| **Gemini 3.1 Flash-Lite** | Simple tagging, market matching, basic summaries | $0.25 / $1.50 | ~$0.06 | ~$1.80 |
| **Gemini 3.8 Flash** | Deeper reasoning on rules and news explanations | $0.75 / $3.75 (until Dec 31, 2026) | ~$0.16 | ~$4.75 |

*(Note: Gemini 3.8 Flash's introductory rate doubles to $1.50 / $7.50 on January 1, 2027, bringing the same workload to roughly $0.32/day or $9.50/month.)*

### Cost Controls to Keep in Mind
* **Thinking tokens:** Internal **thinking tokens** (reasoning steps before answering) are billed as output tokens ([FavTray](https://favtray.com/blog/gemini-api-pricing)), which can double or triple output usage if left at maximum.
* **Live web search (grounding):** **Google Search grounding** includes a free monthly pool on [Gemini 3 and newer models](https://klymentiev.com/blog/gemini-api-pricing) (such as 5,000 free requests/month on Flash, then $14 per 1,000 searches). At ~30–60 calls/day, usage stays within the free pool.
* **Cache AI outputs:** Only call Gemini when a market is added, when a major odds swing occurs, or when a market closes—save the generated text in the database so dashboard loads cost $0.
* **Batch API:** Use Google's **Batch API** ([50% discount](https://favtray.com/blog/gemini-api-pricing)) for non-urgent overnight summaries.

