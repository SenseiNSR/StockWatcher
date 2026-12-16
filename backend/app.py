"""StockWatcher API + static dashboard. Run: uvicorn backend.app:app --reload"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import backtest, bots, explain, market, news, newsdb, paper, screen

app = FastAPI(title="StockWatcher")
ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
_pool = ThreadPoolExecutor(max_workers=8)
book = paper.PaperBook(ROOT / "data" / "paper.db")


def _symbol(raw: str) -> str:
    try:
        return market.normalize_symbol(raw)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/quotes")
def quotes(symbols: str = Query(..., description="Comma-separated, e.g. RELIANCE,TCS")):
    syms = [_symbol(s) for s in symbols.split(",") if s.strip()][:30]

    def fetch(sym: str):
        try:
            return market.get_quote(sym)
        except Exception as e:
            return {"symbol": sym, "error": str(e)}

    return list(_pool.map(fetch, syms))


@app.get("/api/history/{symbol}")
def history(symbol: str, range: str = "1mo"):
    sym = _symbol(symbol)
    try:
        return {"symbol": sym, "range": range, "points": market.get_history(sym, range)}
    except LookupError as e:
        raise HTTPException(404, str(e))


@app.get("/api/news/{symbol}")
def company_news(symbol: str):
    sym = _symbol(symbol)
    try:
        return news.get_news(market.search_name(market.company_name(sym)), sym)
    except Exception as e:
        raise HTTPException(502, f"News feed unavailable: {e}")


@app.post("/api/explain/{symbol}")
def explain_move(symbol: str):
    sym = _symbol(symbol)
    try:
        quote = market.get_quote(sym)
        moves = market.recent_moves(sym)
    except LookupError as e:
        raise HTTPException(404, str(e))
    try:
        headlines = news.get_news(market.search_name(quote["name"]), sym, limit=12)
    except Exception:
        headlines = []
    nifty = market.index_change("^NSEI")

    text, engine = explain.explain_move(quote, moves, headlines, nifty)
    return {"quote": quote, "sources": headlines, "explanation": text, "engine": engine,
            "niftyPct": nifty, "volumeRatio": moves.get("volumeRatio")}


# ---------- Paper trading (practice money only; you place every trade) ----------

class OrderIn(BaseModel):
    symbol: str
    side: str
    qty: int = Field(gt=0)
    type: str = "MARKET"
    product: str = "delivery"
    limitPrice: float | None = None
    triggerPrice: float | None = None
    note: str = ""


class ResetIn(BaseModel):
    startCash: float = paper.DEFAULT_CASH


class LimitsIn(BaseModel):
    maxTradePct: float | None = None
    dailyLossLimit: float | None = None


def _paper_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except paper.OrderError as e:
        raise HTTPException(400, str(e))
    except LookupError as e:
        raise HTTPException(404, str(e))


@app.post("/api/paper/orders")
def paper_order(o: OrderIn):
    sym = _symbol(o.symbol)
    if sym.startswith("^"):
        raise HTTPException(400, "Indices can't be traded; pick a stock")
    try:
        market.get_quote(sym)  # make sure the symbol has prices before accepting an order
    except LookupError:
        raise HTTPException(404, f"No price data for {sym}")
    return _paper_call(book.place_order, sym, o.side, o.qty, type=o.type, product=o.product,
                       limit_price=o.limitPrice, trigger_price=o.triggerPrice, note=o.note)


@app.get("/api/paper/orders")
def paper_orders(status: str | None = None, limit: int = 100):
    book.process()
    return book.orders(status)[:limit]


@app.delete("/api/paper/orders/{order_id}")
def paper_cancel(order_id: int):
    return _paper_call(book.cancel_order, order_id)


@app.get("/api/paper/portfolio")
def paper_portfolio():
    try:
        return book.portfolio()
    except LookupError as e:
        raise HTTPException(502, f"Prices unavailable: {e}")


@app.get("/api/paper/stats")
def paper_stats():
    """Your trading record: closed-trade stats plus account value vs the Nifty 50 over time."""
    out = {"trades": book.trade_stats()}
    try:
        out["curve"] = book.equity_curve(market.daily_closes)
    except Exception as e:  # history is a nice-to-have; the stats still work without it
        out["curve"] = None
        out["curveError"] = f"Price history unavailable: {e}"
    return out


@app.put("/api/paper/limits")
def paper_limits(l: LimitsIn):
    _paper_call(book.set_limits, max_trade_pct=l.maxTradePct, daily_loss_limit=l.dailyLossLimit)
    return book.portfolio()


@app.post("/api/paper/reset")
def paper_reset(r: ResetIn):
    _paper_call(book.reset, r.startCash)
    return book.portfolio()


# ---------- Time machine: test YOUR rule on past prices ----------

class BacktestIn(BaseModel):
    symbol: str
    rule: str
    params: dict = {}
    start: str
    end: str
    capital: float = 100_000.0
    stopLossPct: float | None = None


@app.get("/api/backtest/rules")
def backtest_rules():
    return {k: {"name": v["name"], "help": v["help"],
                "params": {p: {"default": d, "min": lo, "max": hi} for p, (d, lo, hi) in v["params"].items()}}
            for k, v in backtest.RULES.items()}


@app.post("/api/backtest")
def run_backtest(b: BacktestIn):
    from datetime import date, timedelta
    sym = _symbol(b.symbol)
    if sym.startswith("^"):
        raise HTTPException(400, "Pick a stock, not an index")
    try:
        start, end = date.fromisoformat(b.start), date.fromisoformat(b.end)
    except ValueError:
        raise HTTPException(400, "Dates must look like 2024-01-31")
    end = min(end, date.today())
    if start >= end:
        raise HTTPException(400, "The start date must be before the end date")
    if (end - start).days > 366 * 20:
        raise HTTPException(400, "Test at most 20 years at a time")
    try:
        params = backtest.check_params(b.rule, b.params)
    except backtest.BacktestError as e:
        raise HTTPException(400, str(e))

    # Fetch extra days before the start so the rule's indicators are ready on day one.
    warm = (start - timedelta(days=int(backtest.lookback(b.rule, params) * 1.6) + 15)).isoformat()
    try:
        bars = market.daily_bars(sym, warm, end.isoformat())
    except Exception as e:
        raise HTTPException(502, f"Price history unavailable: {e}")
    if not bars:
        raise HTTPException(404, f"No price history for {sym} in that range")
    try:
        bench = market.daily_bars("^NSEI", start.isoformat(), end.isoformat())
    except Exception:
        bench = None  # the comparison line is optional
    try:
        result = backtest.run(bars, b.rule, params, start=start.isoformat(), capital=b.capital,
                              stop_loss_pct=b.stopLossPct, benchmark=bench)
    except backtest.BacktestError as e:
        raise HTTPException(400, str(e))
    result["symbol"] = sym
    return result


# ---------- Screen: facts that match YOUR conditions (listed A-Z, never ranked) ----------

class ScreenIn(BaseModel):
    universe: str = "watchlist"     # watchlist | nifty50 | custom
    symbols: list[str] = []         # used for watchlist and custom
    filters: dict = {}


@app.get("/api/screen/filters")
def screen_filters():
    return {"filters": {k: {"label": label, "kind": kind} for k, (label, kind) in screen.FILTERS.items()},
            "universes": {"watchlist": "My watchlist", "nifty50": "Nifty 50 (list may be out of date)",
                          "custom": "My own list"}}


@app.post("/api/screen")
def run_screen(s: ScreenIn):
    if s.universe == "nifty50":
        raw = screen.NIFTY50
    elif s.universe in ("watchlist", "custom"):
        raw = s.symbols
    else:
        raise HTTPException(400, "Universe must be watchlist, nifty50 or custom")
    syms = list(dict.fromkeys(_symbol(x) for x in raw if x.strip() and not x.strip().startswith("^")))
    try:
        return screen.run(syms, s.filters, screen.fetch_bars)
    except screen.ScreenError as e:
        raise HTTPException(400, str(e))


# ---------- Bots: rule-following auto-traders on practice money (PAPER ONLY) ----------

def _bot(bot_id: str) -> tuple[dict, "bots.Bot"]:
    cfg = bots.load_config()
    for b in cfg["bots"]:
        if b["id"] == bot_id:
            return cfg, bots.Bot(b)
    raise HTTPException(404, f"No bot '{bot_id}'")


@app.get("/api/bots")
def bots_list():
    cfg = bots.load_config()
    out = []
    for b in cfg["bots"]:
        s = bots.Bot(b).summary(market.daily_closes)
        s.pop("curve", None)
        s["backtest"] = {k: v for k, v in (bots.saved_backtest(b["id"]) or {}).items() if k != "curve"} or None
        out.append(s)
    return {"bots": out, "scorecard": cfg["scorecard"], "universe": cfg.get("universe", "nifty50"),
            "newsArchive": newsdb.stats()}


@app.get("/api/bots/{bot_id}")
def bot_detail(bot_id: str):
    cfg, bot = _bot(bot_id)
    s = bot.summary(market.daily_closes)
    bt = bots.saved_backtest(bot_id)
    s["backtest"] = bt
    s["decisions"] = bot.decisions(limit=150)
    s["openOrders"] = bot.book.orders("open")
    s["scorecardItems"] = bots.scorecard(s, bt, cfg["scorecard"], bot.book._today())
    return s


@app.post("/api/bots/{bot_id}/backtest")
def bot_backtest(bot_id: str, years: int = Query(3, ge=1, le=10)):
    cfg, bot = _bot(bot_id)
    try:
        return bots.backtest_bot(cfg, bot.cfg, years)
    except backtest.BacktestError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, f"Price history unavailable: {e}")


class MarksIn(BaseModel):
    minDays: int = Field(ge=1, le=3650)
    minTrades: int = Field(ge=1, le=10000)
    beatNifty: bool = True
    maxDrawdownPct: float = Field(gt=0, le=100)
    maxWinRateGap: float = Field(gt=0, le=100)


@app.put("/api/bots/scorecard")
def bots_scorecard(m: MarksIn):
    cfg = bots.load_config()
    cfg["scorecard"] = m.model_dump()
    bots.save_config(cfg)
    return cfg["scorecard"]


app.mount("/static", StaticFiles(directory=FRONTEND), name="static")


@app.get("/")
def index():
    return FileResponse(FRONTEND / "index.html")
