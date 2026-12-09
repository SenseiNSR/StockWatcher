"""Fact-only screen: list the stocks that meet conditions YOU set, e.g. "volume over 2x its
20-day average" or "within 3% of its 52-week high".

It reports facts about price and volume. Matches are listed A-Z, never ranked or scored,
and nothing here says whether to buy or sell.
"""
from __future__ import annotations

import time

from .backtest import rsi, sma

# Nifty 50 constituents as last known when this was written (mid-2026). NSE rebalances the index
# twice a year, so this list can go out of date: edit it here. Symbols with no data are skipped.
NIFTY50 = [
    "ADANIENT", "ADANIPORTS", "APOLLOHOSP", "ASIANPAINT", "AXISBANK", "BAJAJ-AUTO", "BAJFINANCE",
    "BAJAJFINSV", "BEL", "BHARTIARTL", "CIPLA", "COALINDIA", "DRREDDY", "EICHERMOT", "ETERNAL",
    "GRASIM", "HCLTECH", "HDFCBANK", "HDFCLIFE", "HINDALCO", "HINDUNILVR", "ICICIBANK", "INDIGO",
    "INFY", "ITC", "JIOFIN", "JSWSTEEL", "KOTAKBANK", "LT", "M&M", "MARUTI", "MAXHEALTH",
    "NESTLEIND", "NTPC", "ONGC", "POWERGRID", "RELIANCE", "SBILIFE", "SBIN", "SHRIRAMFIN",
    "SUNPHARMA", "TATACONSUM", "TMPV", "TATASTEEL", "TCS", "TECHM", "TITAN", "TRENT",
    "ULTRACEMCO", "WIPRO",
]
MAX_SYMBOLS = 100

# name: (label, kind) where kind is "min" (value >= x), "max" (value <= x) or "side" (above/below).
FILTERS = {
    "changeMin": ("Today's change at least (%)", "min"),
    "changeMax": ("Today's change at most (%)", "max"),
    "volRatioMin": ("Volume vs 20-day average at least (x)", "min"),
    "nearHighPct": ("Within this % of the 52-week high", "max"),
    "nearLowPct": ("Within this % of the 52-week low", "max"),
    "vsSma50": ("Price vs 50-day average", "side"),
    "vsSma200": ("Price vs 200-day average", "side"),
    "rsiMin": ("RSI (14) at least", "min"),
    "rsiMax": ("RSI (14) at most", "max"),
    "priceMin": ("Price at least (₹)", "min"),
    "priceMax": ("Price at most (₹)", "max"),
}
# which metric each filter reads
_METRIC = {"changeMin": "changePct", "changeMax": "changePct", "volRatioMin": "volumeRatio",
           "nearHighPct": "fromHighPct", "nearLowPct": "fromLowPct", "vsSma50": "vsSma50Pct",
           "vsSma200": "vsSma200Pct", "rsiMin": "rsi14", "rsiMax": "rsi14",
           "priceMin": "price", "priceMax": "price"}


class ScreenError(ValueError):
    pass


def metrics(symbol: str, bars: list[dict]) -> dict | None:
    """Facts from ~1 year of daily bars [{"d","c","h","l","v"}], oldest first. None if too little data."""
    if len(bars) < 2:
        return None
    closes = [b["c"] for b in bars]
    last, prev = bars[-1], bars[-2]
    vols = [b["v"] for b in bars]
    hi = max(b["h"] for b in bars)
    lo = min(b["l"] for b in bars)
    s50, s200 = sma(closes, 50)[-1], sma(closes, 200)[-1]
    avg_vol = sum(vols[-21:-1]) / 20 if len(vols) >= 21 else None
    r = rsi(closes, 14)[-1]
    rnd = lambda x, n=2: None if x is None else round(x, n)
    return {
        "symbol": symbol,
        "asOf": last["d"],
        "price": rnd(last["c"]),
        "changePct": rnd((last["c"] - prev["c"]) / prev["c"] * 100) if prev["c"] else None,
        "volumeRatio": rnd(last["v"] / avg_vol) if avg_vol else None,
        "high52": rnd(hi), "low52": rnd(lo),
        "fromHighPct": rnd((hi - last["c"]) / hi * 100) if hi else None,   # how far below the high
        "fromLowPct": rnd((last["c"] - lo) / lo * 100) if lo else None,    # how far above the low
        "vsSma50Pct": rnd((last["c"] - s50) / s50 * 100) if s50 else None,
        "vsSma200Pct": rnd((last["c"] - s200) / s200 * 100) if s200 else None,
        "rsi14": rnd(r, 1),
    }


def check_filters(filters: dict | None) -> dict:
    out = {}
    for key, val in (filters or {}).items():
        if val is None or val == "":
            continue
        if key not in FILTERS:
            raise ScreenError(f"Unknown filter '{key}'")
        if FILTERS[key][1] == "side":
            if val not in ("above", "below"):
                raise ScreenError(f"{FILTERS[key][0]} must be 'above' or 'below'")
        elif not isinstance(val, (int, float)) or isinstance(val, bool):
            raise ScreenError(f"{FILTERS[key][0]} must be a number")
        elif key in ("nearHighPct", "nearLowPct", "volRatioMin", "priceMin", "priceMax") and val < 0:
            raise ScreenError(f"{FILTERS[key][0]} can't be negative")
        out[key] = val
    if not out:
        raise ScreenError("Set at least one condition")
    return out


def matches(row: dict, filters: dict) -> bool:
    for key, want in filters.items():
        val = row.get(_METRIC[key])
        if val is None:
            return False  # can't confirm the condition, so it doesn't match
        kind = FILTERS[key][1]
        if kind == "min" and val < want:
            return False
        if kind == "max" and val > want:
            return False
        if kind == "side" and (val <= 0 if want == "above" else val >= 0):
            return False
    return True


def run(symbols: list[str], filters: dict, fetch) -> dict:
    """fetch(symbols) -> {symbol: bars}. Returns matches A-Z plus what couldn't be checked."""
    f = check_filters(filters)
    if not symbols:
        raise ScreenError("No stocks to screen")
    if len(symbols) > MAX_SYMBOLS:
        raise ScreenError(f"Screen at most {MAX_SYMBOLS} stocks at a time")
    data = fetch(symbols)
    rows, missing = [], []
    for sym in symbols:
        m = metrics(sym, data.get(sym) or [])
        (rows if m else missing).append(m or sym)
    hits = sorted((r for r in rows if matches(r, f)), key=lambda r: r["symbol"])
    return {"filters": f, "checked": len(rows), "missing": missing, "matches": hits}


# ---- data -------------------------------------------------------------------------------

_CACHE_TTL = 300
_cache: dict[str, tuple[float, list]] = {}


def fetch_bars(symbols: list[str]) -> dict[str, list[dict]]:
    """One year of daily bars for many symbols in a single yfinance request (cached 5 minutes)."""
    import yfinance as yf

    now = time.time()
    out = {s: _cache[s][1] for s in symbols if s in _cache and now - _cache[s][0] < _CACHE_TTL}
    todo = [s for s in symbols if s not in out]
    if todo:
        df = yf.download(todo, period="1y", interval="1d", group_by="ticker", auto_adjust=False,
                         threads=True, progress=False)
        for sym in todo:
            try:
                sub = df[sym] if len(todo) > 1 else df.droplevel(0, axis=1) if df.columns.nlevels > 1 else df
                sub = sub.dropna(subset=["Close"])
                bars = [{"d": idx.strftime("%Y-%m-%d"), "o": float(r["Open"]), "c": float(r["Close"]), "h": float(r["High"]),
                         "l": float(r["Low"]), "v": float(r["Volume"] or 0)} for idx, r in sub.iterrows()]
            except (KeyError, ValueError):
                bars = []
            _cache[sym] = (now, bars)
            out[sym] = bars
    return out
