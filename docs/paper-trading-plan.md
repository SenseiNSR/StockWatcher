# Paper trading mode: plan

Status: phases 1–4 (engine, API + UI, journal stats, backtest) done 2026-12-09; phase 5 (optional filter screen) not started.
v1 is long-only: you can sell only what you hold.

## Guiding rule

StockWatcher never gives buy/sell/hold calls (SEBI-regulated advice). Paper trading keeps that:
**you** place every trade and choose every strategy rule; the app only simulates and measures.
No auto-trader that picks stocks, no real broker connection. Every paper screen shows a
"PAPER — no real money" badge.

## Phases

### 1. Paper engine — `backend/paper.py`, SQLite at `data/paper.db` (gitignored)
- Account with ₹10,00,000 practice cash, resettable.
- Orders: market, limit, stop-loss; each marked intraday or delivery.
- Fills at latest quote + small slippage, only during NSE hours (9:15–15:30 IST, Mon–Fri).
  Intraday positions auto square-off at 15:20.
- Indian charges: brokerage, STT, exchange fees, SEBI fee, stamp duty, GST — rates in one editable table.
- User-set guardrails: max capital per trade, daily loss limit that blocks new orders.

### 2. API and UI
- `POST /api/paper/orders`, `GET /api/paper/portfolio`, `GET /api/paper/orders`,
  `DELETE /api/paper/orders/{id}`, `POST /api/paper/reset`.
- Buy/Sell form on each stock page: quantity, order type, "why I'm taking this trade" note.
- Portfolio view: cash, open positions with unrealised P&L, open orders, trade history.

### 3. Journal and stats
- Win rate, average win/loss, expectancy per trade, max drawdown.
- Account-value chart over time vs the Nifty 50.

### 4. "Time machine" backtest
- User picks a preset rule (moving-average crossover, N-day-high breakout, RSI threshold),
  a stock and a date range.
- Replays daily history with charges; compares with buy-and-hold and the Nifty.

### 5. Optional: fact-only filter screen
- User-set filters such as "volume > 2× 20-day average" or "within 2% of 52-week high",
  reusing `market.recent_moves()`. Lists matches; no ranking, no "buy these".

### Tests
pytest for the engine with made-up prices: fills, charges, market hours, guardrails, auto square-off.

## Known limits
- yfinance prices can lag ~15 minutes, so fills are approximate.
- NSE holidays not detected in the first version.

## Before starting
`git init` and a first commit so every step can be undone.

## Later idea
A Claude skill that reviews the trade journal and points out patterns in your own trades
(without recommending trades).
