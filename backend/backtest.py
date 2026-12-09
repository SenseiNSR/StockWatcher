"""'Time machine': replay one of YOUR rules over past daily prices to see how it would have done.

You choose the stock, the rule and its settings; this only measures the result, against simply
buying and holding the stock and against the Nifty 50. It never suggests a rule or a stock.

How a test runs (long only, delivery, one position at a time):
- Signals are read at a day's close and traded at the NEXT day's open, so no rule can peek
  at prices it wouldn't have known yet.
- Each buy uses all the cash available; fills include slippage and Indian delivery charges.
- An optional stop-loss exits when the day's low touches it (at the open instead if the
  stock gaps below it).
- A position still open on the last day is valued at that day's close and marked "open".
Past results don't predict future ones.
"""
from __future__ import annotations

from .paper import SLIPPAGE, charges_for, max_drawdown_pct

RULES = {
    "sma_cross": {
        "name": "Moving-average crossover",
        "params": {"fast": (20, 2, 200), "slow": (50, 3, 400)},
        "help": "Buy when the fast average closes above the slow one; sell when it closes back below.",
    },
    "breakout": {
        "name": "N-day high breakout",
        "params": {"entry": (20, 2, 250), "exit": (10, 2, 250)},
        "help": "Buy when the close beats the highest close of the previous N days; "
                "sell when it falls below the lowest close of the previous M days.",
    },
    "rsi": {
        "name": "RSI threshold",
        "params": {"period": (14, 2, 100), "buyBelow": (30, 1, 99), "sellAbove": (70, 1, 99)},
        "help": "RSI (0-100) measures how strongly the price has been rising or falling. "
                "Buy when it drops below your low level; sell when it rises above your high level.",
    },
}


class BacktestError(ValueError):
    pass


def check_params(rule: str, params: dict | None) -> dict:
    """Fill defaults and validate a rule's settings."""
    if rule not in RULES:
        raise BacktestError(f"Unknown rule '{rule}'. Choose one of: {', '.join(RULES)}")
    out = {}
    for key, (default, lo, hi) in RULES[rule]["params"].items():
        val = (params or {}).get(key, default)
        if not isinstance(val, (int, float)) or isinstance(val, bool) or val != int(val):
            raise BacktestError(f"{key} must be a whole number")
        val = int(val)
        if not lo <= val <= hi:
            raise BacktestError(f"{key} must be between {lo} and {hi}")
        out[key] = val
    if rule == "sma_cross" and out["fast"] >= out["slow"]:
        raise BacktestError("The fast average must be shorter than the slow one")
    if rule == "rsi" and out["buyBelow"] >= out["sellAbove"]:
        raise BacktestError("buyBelow must be lower than sellAbove")
    return out


def lookback(rule: str, p: dict) -> int:
    """Trading days of history a rule needs before its first signal."""
    return {"sma_cross": p.get("slow", 0), "breakout": max(p.get("entry", 0), p.get("exit", 0)),
            "rsi": p.get("period", 0) * 5}[rule]  # RSI smoothing settles after a few periods


# ---- indicators (None until there is enough data) ---------------------------------------

def sma(xs: list[float], n: int) -> list[float | None]:
    out, total = [], 0.0
    for i, x in enumerate(xs):
        total += x
        if i >= n:
            total -= xs[i - n]
        out.append(total / n if i >= n - 1 else None)
    return out


def rsi(xs: list[float], n: int) -> list[float | None]:
    """Wilder's RSI."""
    out: list[float | None] = [None] * len(xs)
    if len(xs) <= n:
        return out
    gains = [max(xs[i] - xs[i - 1], 0) for i in range(1, len(xs))]
    losses = [max(xs[i - 1] - xs[i], 0) for i in range(1, len(xs))]
    ag, al = sum(gains[:n]) / n, sum(losses[:n]) / n
    for i in range(n, len(xs)):
        if i > n:
            ag = (ag * (n - 1) + gains[i - 1]) / n
            al = (al * (n - 1) + losses[i - 1]) / n
        out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def signals(rule: str, p: dict, closes: list[float]) -> list[str | None]:
    """'BUY' / 'SELL' / None for each day, decided from that day's close and earlier."""
    sig: list[str | None] = [None] * len(closes)
    if rule == "sma_cross":
        f, s = sma(closes, p["fast"]), sma(closes, p["slow"])
        for i in range(1, len(closes)):
            if None in (f[i], s[i], f[i - 1], s[i - 1]):
                continue
            if f[i - 1] <= s[i - 1] and f[i] > s[i]:
                sig[i] = "BUY"
            elif f[i - 1] >= s[i - 1] and f[i] < s[i]:
                sig[i] = "SELL"
    elif rule == "breakout":
        for i in range(len(closes)):
            if i >= p["entry"] and closes[i] > max(closes[i - p["entry"]:i]):
                sig[i] = "BUY"
            elif i >= p["exit"] and closes[i] < min(closes[i - p["exit"]:i]):
                sig[i] = "SELL"
    elif rule == "rsi":
        r = rsi(closes, p["period"])
        for i in range(1, len(closes)):
            if r[i] is None or r[i - 1] is None:
                continue
            if r[i - 1] >= p["buyBelow"] > r[i]:
                sig[i] = "BUY"
            elif r[i - 1] <= p["sellAbove"] < r[i]:
                sig[i] = "SELL"
    return sig


# ---- the simulation ---------------------------------------------------------------------

def _max_qty(cash: float, price: float) -> int:
    qty = int(cash // (price * 1.002))  # leave room for charges
    while qty > 0 and qty * price + charges_for("BUY", "delivery", qty, price) > cash:
        qty -= 1
    return qty


def run(bars: list[dict], rule: str, params: dict | None = None, start: str | None = None,
        capital: float = 100_000.0, stop_loss_pct: float | None = None,
        benchmark: list[dict] | None = None) -> dict:
    """bars: [{"d": "YYYY-MM-DD", "o", "h", "l", "c"}, ...] oldest first, including warm-up
    days before `start` so indicators are ready on day one."""
    p = check_params(rule, params)
    if capital <= 0:
        raise BacktestError("Capital must be more than 0")
    if stop_loss_pct is not None and not 0 < stop_loss_pct < 100:
        raise BacktestError("Stop-loss must be between 0 and 100%")
    first = next((i for i, b in enumerate(bars) if start is None or b["d"] >= start), None)
    if first is None or len(bars) - first < 20:
        raise BacktestError("Not enough price history in that date range (need at least 20 trading days)")

    sig = signals(rule, p, [b["c"] for b in bars])
    cash, qty, entry, trades, curve, in_market = capital, 0, None, [], [], 0
    pending: str | None = None  # signal from yesterday's close, to trade at today's open

    for i in range(first, len(bars)):
        b = bars[i]
        if pending == "BUY" and qty == 0:
            px = round(b["o"] * (1 + SLIPPAGE), 2)
            n = _max_qty(cash, px)
            if n:
                fee = charges_for("BUY", "delivery", n, px)
                cash -= n * px + fee
                qty, entry = n, {"date": b["d"], "price": px, "charges": fee}
        elif pending == "SELL" and qty:
            cash = _close(trades, entry, qty, b["d"], b["o"], cash, "Rule said sell")
            qty = 0
        pending = None

        if qty and stop_loss_pct:
            stop = entry["price"] * (1 - stop_loss_pct / 100)
            if b["l"] <= stop:
                cash = _close(trades, entry, qty, b["d"], min(b["o"], stop), cash,
                              f"Stop-loss {stop_loss_pct:g}%")
                qty = 0

        if qty:
            in_market += 1
        curve.append({"d": b["d"], "equity": round(cash + qty * b["c"], 2)})
        if i + 1 < len(bars) and sig[i]:
            pending = sig[i]

    if qty:  # still holding at the end: value at the last close
        last = bars[-1]
        trades.append(_trade(entry, qty, last["d"], last["c"], 0.0, "Still open (valued at last close)"))

    # Buy and hold: all cash into the stock at the first open, held to the end.
    bh_px = round(bars[first]["o"] * (1 + SLIPPAGE), 2)
    bh_qty = _max_qty(capital, bh_px)
    bh_cash = capital - bh_qty * bh_px - charges_for("BUY", "delivery", bh_qty, bh_px)
    for i, pt in enumerate(curve):
        pt["buyHold"] = round(bh_cash + bh_qty * bars[first + i]["c"], 2)

    if benchmark:
        closes = {x["d"]: x["c"] for x in benchmark}
        base, last = None, None
        for pt in curve:
            last = closes.get(pt["d"], last)
            base = base or last
            pt["benchmark"] = round(capital * last / base, 2) if base and last else None

    closed = [t for t in trades if not t["open"]]
    pnls = [t["pnl"] for t in closed]
    wins = [x for x in pnls if x > 0]
    final = curve[-1]["equity"]
    pct = lambda v: round((v - capital) / capital * 100, 2) if v is not None else None
    return {
        "rule": rule, "ruleName": RULES[rule]["name"], "params": p, "stopLossPct": stop_loss_pct,
        "from": bars[first]["d"], "to": bars[-1]["d"], "capital": capital,
        "summary": {
            "finalValue": final,
            "returnPct": pct(final),
            "buyHoldPct": pct(curve[-1]["buyHold"]),
            "benchmarkPct": pct(curve[-1].get("benchmark")),
            "trades": len(closed),
            "winRatePct": round(len(wins) / len(closed) * 100, 1) if closed else None,
            "avgPerTrade": round(sum(pnls) / len(pnls), 2) if pnls else None,
            "maxDrawdownPct": max_drawdown_pct([x["equity"] for x in curve]),
            "buyHoldDrawdownPct": max_drawdown_pct([x["buyHold"] for x in curve]),
            "timeInMarketPct": round(in_market / len(curve) * 100, 1),
            "chargesPaid": round(sum(t["charges"] for t in trades), 2),
        },
        "trades": trades,
        "curve": curve,
    }


def _trade(entry: dict, qty: int, date: str, price: float, sell_fee: float, reason: str) -> dict:
    pnl = (price - entry["price"]) * qty - entry["charges"] - sell_fee
    return {"entryDate": entry["date"], "entryPrice": entry["price"], "exitDate": date,
            "exitPrice": round(price, 2), "qty": qty, "charges": round(entry["charges"] + sell_fee, 2),
            "pnl": round(pnl, 2), "returnPct": round(pnl / (entry["price"] * qty) * 100, 2),
            "reason": reason, "open": reason.startswith("Still open")}


def _close(trades: list, entry: dict, qty: int, date: str, raw_px: float, cash: float, reason: str) -> float:
    px = round(raw_px * (1 - SLIPPAGE), 2)
    fee = charges_for("SELL", "delivery", qty, px)
    trades.append(_trade(entry, qty, date, px, fee, reason))
    return cash + qty * px - fee
