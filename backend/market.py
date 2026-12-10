"""Market data: quotes and price history for NSE/BSE stocks via yfinance."""
from __future__ import annotations

import time
from functools import lru_cache

import yfinance as yf

_QUOTE_TTL = 30  # seconds
_quote_cache: dict[str, tuple[float, dict]] = {}


def normalize_symbol(symbol: str) -> str:
    """'reliance' -> 'RELIANCE.NS'. Keeps explicit .NS / .BO / index (^NSEI) symbols."""
    s = symbol.strip().upper()
    if not s:
        raise ValueError("empty symbol")
    if s.startswith("^") or "." in s:
        return s
    return f"{s}.NS"


@lru_cache(maxsize=256)
def company_name(symbol: str) -> str:
    try:
        info = yf.Ticker(symbol).info
        return info.get("longName") or info.get("shortName") or symbol.split(".")[0]
    except Exception:
        return symbol.split(".")[0]


def search_name(name: str) -> str:
    """'Reliance Industries Limited' -> 'Reliance Industries' (for news search)."""
    for suffix in (" Limited", " Ltd.", " Ltd", " LTD", " LIMITED"):
        if name.endswith(suffix):
            return name[: -len(suffix)].strip()
    return name.strip()


def index_change(symbol: str = "^NSEI") -> float | None:
    """Latest daily % change of the Nifty 50, to tell stock-specific moves from market moves."""
    try:
        return get_quote(symbol)["changePct"]
    except Exception:
        return None


def get_quote(symbol: str) -> dict:
    now = time.time()
    cached = _quote_cache.get(symbol)
    if cached and now - cached[0] < _QUOTE_TTL:
        return cached[1]

    hist = yf.Ticker(symbol).history(period="1mo", interval="1d", auto_adjust=False)
    hist = hist.dropna(subset=["Close"])  # Yahoo sometimes publishes a day's bar before its close
    if hist.empty:
        raise LookupError(f"No data for {symbol}")

    last = hist.iloc[-1]
    price = float(last["Close"])
    prev = float(hist.iloc[-2]["Close"]) if len(hist) > 1 else float(last["Open"])
    change = price - prev
    quote = {
        "symbol": symbol,
        "name": company_name(symbol),
        "price": round(price, 2),
        "prevClose": round(prev, 2),
        "change": round(change, 2),
        "changePct": round(change / prev * 100, 2) if prev else 0.0,
        "dayHigh": round(float(last["High"]), 2),
        "dayLow": round(float(last["Low"]), 2),
        "volume": int(last["Volume"]) if last["Volume"] == last["Volume"] else None,
        "asOf": hist.index[-1].strftime("%Y-%m-%d"),
        "spark": [round(float(c), 2) for c in hist["Close"].tolist()],  # ~1 month of daily closes
    }
    _quote_cache[symbol] = (now, quote)
    return quote


_RANGES = {
    "1d": ("1d", "5m"),
    "5d": ("5d", "30m"),
    "1mo": ("1mo", "1d"),
    "6mo": ("6mo", "1d"),
    "1y": ("1y", "1d"),
    "5y": ("5y", "1wk"),
}


def get_history(symbol: str, rng: str = "1mo") -> list[dict]:
    period, interval = _RANGES.get(rng, _RANGES["1mo"])
    hist = yf.Ticker(symbol).history(period=period, interval=interval)
    if hist.empty:
        raise LookupError(f"No history for {symbol}")
    intraday = interval.endswith("m")
    fmt = "%Y-%m-%d %H:%M" if intraday else "%Y-%m-%d"
    return [
        {"t": idx.strftime(fmt), "c": round(float(row["Close"]), 2)}
        for idx, row in hist.iterrows()
    ]


_CLOSES_TTL = 300  # seconds
_closes_cache: dict[tuple[str, str], tuple[float, list]] = {}


def daily_closes(symbol: str, start: str) -> list[tuple[str, float]]:
    """[(YYYY-MM-DD, close), ...] from `start` (ISO date) to today, oldest first."""
    key = (symbol, start)
    cached = _closes_cache.get(key)
    if cached and time.time() - cached[0] < _CLOSES_TTL:
        return cached[1]
    hist = yf.Ticker(symbol).history(start=start, interval="1d")
    rows = [(idx.strftime("%Y-%m-%d"), round(float(c), 2)) for idx, c in hist["Close"].items() if c == c]  # skip NaN
    _closes_cache[key] = (time.time(), rows)
    return rows


_bars_cache: dict[tuple[str, str, str], tuple[float, list]] = {}


def daily_bars(symbol: str, start: str, end: str) -> list[dict]:
    """Daily OHLC bars [{"d", "o", "h", "l", "c"}] from start to end (ISO dates, inclusive)."""
    key = (symbol, start, end)
    cached = _bars_cache.get(key)
    if cached and time.time() - cached[0] < _CLOSES_TTL:
        return cached[1]
    from datetime import date, timedelta
    end_excl = (date.fromisoformat(end) + timedelta(days=1)).isoformat()  # yfinance's end is exclusive
    hist = yf.Ticker(symbol).history(start=start, end=end_excl, interval="1d", auto_adjust=True)
    rows = [{"d": idx.strftime("%Y-%m-%d"), "o": round(float(r["Open"]), 2), "h": round(float(r["High"]), 2),
             "l": round(float(r["Low"]), 2), "c": round(float(r["Close"]), 2)}
            for idx, r in hist.iterrows() if r["Close"] == r["Close"]]  # skip NaN rows
    _bars_cache[key] = (time.time(), rows)
    return rows


def recent_moves(symbol: str) -> dict:
    """Daily closes for the last ~10 sessions, used as context for explanations."""
    hist = yf.Ticker(symbol).history(period="1y", interval="1d")
    closes = [(idx.strftime("%Y-%m-%d"), round(float(c), 2)) for idx, c in hist["Close"].items()]
    week_change = None
    if len(closes) >= 6:
        week_change = round((closes[-1][1] - closes[-6][1]) / closes[-6][1] * 100, 2)
    vols = hist["Volume"].tolist()
    volume_ratio = None
    if len(vols) >= 21 and sum(vols[-21:-1]):
        volume_ratio = round(vols[-1] / (sum(vols[-21:-1]) / 20), 2)
    return {
        "closes": closes[-10:],
        "weekChangePct": week_change,
        "volumeRatio": volume_ratio,  # today's volume vs 20-day average
        "high52": round(float(hist["High"].max()), 2) if not hist.empty else None,
        "low52": round(float(hist["Low"].min()), 2) if not hist.empty else None,
    }
