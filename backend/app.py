"""StockWatcher API + static dashboard. Run: uvicorn backend.app:app --reload"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import explain, market, news

app = FastAPI(title="StockWatcher")
FRONTEND = Path(__file__).resolve().parent.parent / "frontend"
_pool = ThreadPoolExecutor(max_workers=8)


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


app.mount("/static", StaticFiles(directory=FRONTEND), name="static")


@app.get("/")
def index():
    return FileResponse(FRONTEND / "index.html")
