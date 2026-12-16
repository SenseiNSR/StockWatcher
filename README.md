# StockWatcher

A watchlist dashboard for Indian stocks (NSE/BSE) with price charts, a news feed, and an
**"Explain this move"** button. The button finds the recent news that most likely caused a price move
and explains it in plain language, with numbered sources.

StockWatcher explains what happened. It does **not** give buy/sell/hold calls or price targets. In India,
stock recommendations are regulated advice that needs SEBI registration.

## Stack

| Part | Tech |
|---|---|
| Backend | Python, FastAPI |
| Prices & history | Yahoo Finance via `yfinance` (free, may be delayed) |
| News | Google News RSS search, India edition (free, no key) |
| Explanations | Built-in keyword rules (free, offline); optional AI engines |
| Frontend | Plain HTML/CSS/JS + Chart.js |

## Run it (Windows, PowerShell)

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m uvicorn backend.app:app --port 8000 --reload
```

Open http://localhost:8000.

### How "Explain this move" works (free)

The built-in explainer is free, works offline and needs no API key. It:

- compares the stock's move with the Nifty 50, to separate company news from market-wide moves
- checks trading volume against its 20-day average (heavy volume usually means real news)
- notes when the price is near its 52-week high or low
- picks out recent headlines that match the move (results, brokerage notes, sector news, orders,
  regulatory notices and similar) and cites them as [1], [2]

It uses keyword rules, not AI, so it shows which headlines are likely related rather than proving a cause.

Optional AI engines are supported but not needed: a local Ollama model (if one is running) or the
Claude API (only if `ANTHROPIC_API_KEY` is set).

## Symbols

Type `SBIN` and it becomes `SBIN.NS` (NSE). Use `.BO` for BSE (for example `500325.BO`) and `^NSEI` for the Nifty 50.
Your watchlist is saved in the browser.

## API

| Endpoint | What it returns |
|---|---|
| `GET /api/quotes?symbols=RELIANCE,TCS` | Latest price, change, day range |
| `GET /api/history/{symbol}?range=1d\|5d\|1mo\|6mo\|1y\|5y` | Closing prices for the chart |
| `GET /api/news/{symbol}` | Recent headlines |
| `POST /api/explain/{symbol}` | AI explanation + the sources it cited |
| `POST /api/paper/orders` | Place a paper (practice) order: `{symbol, side, qty, type, product, limitPrice, triggerPrice, note}` |
| `GET /api/paper/orders?status=open` | Paper orders, newest first |
| `DELETE /api/paper/orders/{id}` | Cancel a waiting paper order |
| `GET /api/paper/portfolio` | Practice cash, positions, P&L and charges paid |
| `GET /api/paper/stats` | Your record: win rate, average win/loss, profit factor, max drawdown, account value vs Nifty 50 by day |
| `GET /api/backtest/rules` | The rules you can test and their settings |
| `POST /api/backtest` | Replay your rule: `{symbol, rule, params, start, end, capital, stopLossPct}` |
| `GET /api/screen/filters` | The conditions you can screen on |
| `POST /api/screen` | Stocks meeting your conditions, A to Z: `{universe: watchlist\|nifty50\|custom, symbols, filters}` |
| `PUT /api/paper/limits` | Your guardrails: `{maxTradePct, dailyLossLimit}` |
| `POST /api/paper/reset` | Start over: `{startCash}` |

## Paper trading

Practise with ₹10,00,000 of pretend money: switch to **Paper** in the header for your portfolio, or use the
**Practice order** form on any stock. You choose every trade; StockWatcher never suggests one, and no real
order is ever placed. Fills use delayed prices plus a small slippage, Indian charges (brokerage, STT, stamp
duty, exchange and SEBI fees, GST) are estimated, intraday positions close at 15:20, and your own guardrails
can cap each buy and stop buying after a bad day. Data is stored locally in `data/paper.db`.

### Time machine (Backtest)

Pick a stock, a date range and one of three rules (moving-average crossover, N-day high breakout or RSI
threshold), set its numbers and an optional stop-loss, and see how it would have done against buying and
holding the stock and against the Nifty 50. Signals are read at the close and traded at the next day's open,
with slippage and delivery charges. It tests your rule; it doesn't suggest one, and past results don't
predict future ones.

### Screen

Set conditions such as "volume at least 2× its 20-day average", "within 3% of the 52-week high" or
"above its 200-day average", and check them against your watchlist, the Nifty 50 or your own list.
Matching stocks are listed A to Z with the numbers behind each condition; nothing is ranked or scored.
The Nifty 50 list is written into `backend/screen.py` and can go out of date when NSE rebalances the index.

Run the tests: `.venv\Scripts\python -m pip install -r requirements-dev.txt` then `.venv\Scripts\python -m pytest`.

## Ideas for later

- Auto-flag big movers (for example ±3%) and pre-generate their explanations
- Hindi and regional-language explanations
- An MCP server so you can ask Claude "what happened with my watchlist today?"

## Bots (paper auto-trading)

Three bots (crossover, breakout, RSI), each following one fixed rule on its own ₹10,00,000 practice account across the
Nifty 50. **Paper only: nothing connects to a broker.**

- 15:40: each bot reads the day's close and queues buys/sells for the next open, writing the reason for every decision.
- 09:30: queued orders fill as paper market orders, and every buy gets a stop-loss (8% by default).
- Every 5 minutes until 15:30: stop-losses are checked.
- Windows Task Scheduler runs `run_bots.pyw` (hidden, via pythonw) at 09:00 Mon–Fri (task "StockWatcher paper bots"). The laptop must be on
  and awake until ~15:45. A late start catches up, and each step runs once per day. Log: `data/bots/runner.log`.
- The app itself starts hidden at Windows log-on (task "StockWatcher app server", `run_server.pyw`), so
  http://localhost:8000 is always up. Log: `data/server.log`.
- Settings are in `data/bots/config.json` (rules, stop-loss, max positions, pass marks).
- The Bots tab compares live results with a backtest of the same bot code and a "ready for real money?" scorecard
  against your own pass marks. It is a measurement, not a recommendation.
- Manual run: `python -m backend.bots scan` (scan the latest close) or `python -m backend.bots day` (a full day).

### Bot #4: the ML bot

Instead of a hand-written rule, a machine-learning model (`backend/ml.py`, scikit-learn) scores every
Nifty 50 stock each evening: "what's the chance this stock beats the typical Nifty 50 stock over the next
10 trading days, starting from tomorrow's open?" It uses 17 price and volume features (returns, distance
from moving averages, RSI, volatility, volume surge, distance from the 1-year high and low, and
market-wide trend and breadth). The bot holds the top 5, sells a stock once it drops below #10 in the ranking
(after at least 14 days) or hits its 8% stop-loss, and is retrained monthly.

- `python -m backend.bots evaluate-ml`: train on 2013–2022, choose settings on 2023, test on 2024 onward.
  Results go to `data/bots/ml_report.json` and show in the Bots tab. See `docs/ml-bot-results.md`.
- `python -m backend.bots train-ml`: retrain the live model now.
- News sentiment is not used yet. Free news has no history, so `backend/newsdb.py` saves the Nifty 50's
  headlines after every close (`data/news.db`, or `python -m backend.bots news`) to build one.

## License

Copyright (c) 2026 Nahar Singh Rana. All rights reserved.

This code is public so it can be read and reviewed. You may not copy, modify, redistribute or use it, in whole or in part, without written permission.
