# TradingBots: project context

This file carries over the planning done in a Claude chat on 16 Dec 2026. Read it before starting work.

## Goal
Build an ML-driven trading bot for Indian stocks (NSE, Nifty 50) that combines ideas from three research papers. It runs on paper money first and is compared honestly against simple rule-based bots. It also serves as a CV project for AI/ML and trading-firm roles.

## Related project: StockWatcher (reuse it, don't rebuild it)
Location: `C:\Users\nahar\OneDrive\Desktop\StockWatcher` (private repo github.com/SenseiNSR/StockWatcher). It is a FastAPI + JavaScript app that already has:
- A paper-trading engine with market, limit and stop-loss orders, delivery and intraday trades, 15:20 square-off, slippage, full Indian charges (brokerage, STT, stamp duty, exchange and SEBI fees, GST), and per-trade and per-day risk limits
- A backtester that fills orders at the next day's open (no look-ahead), with MA crossover, breakout and RSI rules plus stop-losses, benchmarked against buy-and-hold and the Nifty 50
- A Nifty 50 screen (about 7 s, batched downloads and caching)
- Three rule-based paper-trading bots run daily by Windows Task Scheduler, each logging the reason for every decision
- A live-versus-backtest scorecard and 62 pytest tests
- Information only by design: no buy/sell advice shown to others (SEBI)

Plan: TradingBots lives **inside StockWatcher** (this folder). The new ML model becomes **Bot #4** and is scored against the three rule bots with StockWatcher's backtester, engine and scorecard. First, inspect the existing bot, backtester and engine interfaces (see `backend/`, `run_bots.pyw` and `tests/`), then add Bot #4 in the same style without breaking the 62 existing tests.

## Research basis
1. **DeepLOB** (Zhang, Zohren, Roberts, arXiv 1808.03668) on the **FI-2010** order-book dataset (CC BY 4.0). It predicts moves over milliseconds to seconds and needs tick data plus low latency, so it is **not used in the live bot**. It could later inform order-execution timing. LOBCAST (arXiv 2308.01915) found that most LOB models overfit FI-2010.
2. **StockNet** (Xu & Cohen, ACL 2018), dataset at github.com/yumoxu/stocknet-dataset (tweets plus prices, 88 US stocks). It provides a daily sentiment and price signal. For India, use news headlines instead of tweets.
3. **FinRL / FinRL-Meta** (AI4Finance, NeurIPS 2022 Datasets and Benchmarks, MIT licence). It is an RL agent that outputs portfolio weights and will be the decision layer.

## Architecture
1. Signal layer: daily news sentiment plus a price model (StockNet-style)
2. Decision layer: a FinRL agent whose state includes prices, indicators and sentiment, outputting portfolio weights
3. Risk layer: hard rules the model cannot override (max position size, stop-loss, daily loss limit, kill switch)
4. Execution: StockWatcher's paper engine now, a broker API only later

## Build order
1. News-sentiment pipeline for Nifty 50 stocks, storing a daily score per stock
2. A simple up/down-tomorrow classifier on prices plus sentiment, run through the no-look-ahead backtester with a strict time-based train/validation/test split
3. Only if step 2 beats the rule bots out of sample after costs: add a FinRL agent for position sizing
4. Run it as Bot #4 on paper money for 2 to 3 months before considering real money

## Constraints
- Keep buy/sell signals private to the user. Showing or selling them to others counts as investment advice or research, which needs SEBI registration.
- Real auto-trading in India falls under SEBI's retail algo framework (circular of 4 Feb 2025, broker compliance by April 2026): a broker-approved API, an Algo ID, a static IP and a kill switch. Check the broker's current rules before going live. Signal mode, where the user places orders manually, avoids this.
- Evaluate honestly: report fees, slippage and out-of-sample results, including where the model fails.
- Not financial advice. This is an experiment and a portfolio project.

## Working with the user
Windows PC, VS Code, PowerShell. Give **one command at a time** and tell them to clear the line first, because pasted commands have merged before.
