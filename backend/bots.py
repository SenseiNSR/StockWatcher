"""Paper-trading bots: each bot follows one fixed rule on its own practice account. PAPER ONLY.

Nothing here connects to a broker or places a real order. Each bot is a PaperBook in
data/bots/<id>.db, so its fills, charges and stats work exactly like the Paper tab.

Daily routine (run by `python -m backend.bots day`, see main()):
  09:30  place the orders queued by last session's scan, as market orders at the open;
         every new position gets a stop-loss order right away
  every 5 min until 15:30   check stop-losses
  15:40  scan: read today's close for every stock and queue tomorrow's buys and sells,
         writing down the reason for each decision (and for skipped ones)

The same decision code runs in `simulate()` over past prices, so a bot's backtest and its
live paper run can be compared like for like.
"""
from __future__ import annotations

import json
import sqlite3
import tempfile
import time as _time
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Callable

from . import backtest
from .paper import IST, PaperBook, is_market_open, max_drawdown_pct

BOT_DIR = Path(__file__).resolve().parent.parent / "data" / "bots"
CONFIG = BOT_DIR / "config.json"

DEFAULT_CONFIG = {
    "universe": "nifty50",
    "bots": [
        {"id": "crossover", "name": "Crossover bot", "rule": "sma_cross", "params": {"fast": 20, "slow": 50},
         "stopLossPct": 8, "maxPositions": 5, "capital": 1_000_000, "dailyLossLimitPct": 5},
        {"id": "breakout", "name": "Breakout bot", "rule": "breakout", "params": {"entry": 20, "exit": 10},
         "stopLossPct": 8, "maxPositions": 5, "capital": 1_000_000, "dailyLossLimitPct": 5},
        {"id": "rsi", "name": "RSI bot", "rule": "rsi", "params": {"period": 14, "buyBelow": 30, "sellAbove": 70},
         "stopLossPct": 8, "maxPositions": 5, "capital": 1_000_000, "dailyLossLimitPct": 5},
        # Bot #4: a machine-learning model (backend/ml.py) instead of a hand-written rule.
        {"id": "ml", "name": "ML bot", "rule": "ml",
         "params": {"kind": "gbm", "horizon": 10, "topN": 5, "buyAbove": 0.52, "sellBelow": 0.45,
                    "exitRank": 10, "minHoldDays": 14},  # chosen on the 2023 validation year
         "stopLossPct": 8, "maxPositions": 5, "capital": 1_000_000, "dailyLossLimitPct": 5},
    ],
    # Your pass marks for "ready for real money?". A measurement, not a recommendation.
    "scorecard": {"minDays": 90, "minTrades": 30, "beatNifty": True, "maxDrawdownPct": 15, "maxWinRateGap": 15},
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session TEXT NOT NULL,          -- trading day whose close produced the decision
    symbol TEXT NOT NULL,
    action TEXT NOT NULL,           -- BUY | SELL
    reason TEXT NOT NULL,
    status TEXT NOT NULL,           -- queued | placed | skipped | rejected
    detail TEXT,
    order_id INTEGER,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


# ---- config -------------------------------------------------------------------------------

def load_config(path: Path | None = None) -> dict:
    path = path or CONFIG
    if path.exists():
        cfg = json.loads(path.read_text(encoding="utf-8"))
        cfg.setdefault("scorecard", DEFAULT_CONFIG["scorecard"])
        have = {b["id"] for b in cfg["bots"]} | set(cfg.get("removedBots", []))
        new = [b for b in DEFAULT_CONFIG["bots"] if b["id"] not in have]
        if new:  # bots added in a later version join automatically (list an id in "removedBots" to opt out)
            cfg["bots"] += json.loads(json.dumps(new))
            save_config(cfg, path)
        return cfg
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(DEFAULT_CONFIG, indent=2), encoding="utf-8")
    return json.loads(json.dumps(DEFAULT_CONFIG))


def save_config(cfg: dict, path: Path | None = None) -> None:
    path = path or CONFIG
    path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def universe(cfg: dict) -> list[str]:
    from .screen import NIFTY50
    syms = NIFTY50 if cfg.get("universe", "nifty50") == "nifty50" else cfg["universe"]
    return [s if "." in s else f"{s}.NS" for s in syms]


# ---- rule events: what the rule says on each day, and why ---------------------------------

def rule_events(rule: str, params: dict, bars: list[dict]) -> dict[str, tuple[str, str]]:
    """{date: (BUY|SELL, plain-language reason)} for every day the rule fires.
    Each day's decision uses only that day's close and earlier ones."""
    p = backtest.check_params(rule, params)
    closes = [b["c"] for b in bars]
    sig = backtest.signals(rule, p, closes)
    if rule == "sma_cross":
        f, s = backtest.sma(closes, p["fast"]), backtest.sma(closes, p["slow"])
    elif rule == "rsi":
        r = backtest.rsi(closes, p["period"])
    out = {}
    for i, act in enumerate(sig):
        if not act:
            continue
        c = closes[i]
        if rule == "sma_cross":
            word = "above" if act == "BUY" else "below"
            why = f"{p['fast']}-day average (₹{f[i]:,.2f}) crossed {word} the {p['slow']}-day (₹{s[i]:,.2f})"
        elif rule == "breakout":
            if act == "BUY":
                why = f"Closed at ₹{c:,.2f}, above the {p['entry']}-day high of ₹{max(closes[i - p['entry']:i]):,.2f}"
            else:
                why = f"Closed at ₹{c:,.2f}, below the {p['exit']}-day low of ₹{min(closes[i - p['exit']:i]):,.2f}"
        else:
            why = (f"RSI({p['period']}) fell to {r[i]:.1f}, below {p['buyBelow']}" if act == "BUY"
                   else f"RSI({p['period']}) rose to {r[i]:.1f}, above {p['sellAbove']}")
        out[bars[i]["d"]] = (act, why)
    return out


def rule_name(rule: str) -> str:
    return "Machine-learning model" if rule == "ml" else backtest.RULES[rule]["name"]


def warmup_days(cfg: dict) -> int:
    from . import ml
    if cfg["rule"] == "ml":
        return 365 * ml.WARMUP_YEARS
    return int(backtest.lookback(cfg["rule"], cfg["params"]) * 1.6) + 15


def bot_events(cfg: dict, data: dict[str, list[dict]], model: dict | None = None,
               since: str | None = None) -> dict[str, dict[str, tuple]]:
    """{symbol: {date: (BUY|SELL, reason[, score])}} for a bot, whatever its kind."""
    if cfg["rule"] == "ml":
        from . import ml
        model = model or ml.live_model(list(data), cfg["params"], history)
        return ml.events(model, cfg["params"], data, since=since)
    return {s: rule_events(cfg["rule"], cfg["params"], b) for s, b in data.items() if b}


# ---- one bot ------------------------------------------------------------------------------

class Bot:
    def __init__(self, cfg: dict, root: Path | None = None, price_fn: Callable[[str], float] | None = None,
                 clock: Callable[[], datetime] | None = None):
        self.cfg = cfg
        self.id = cfg["id"]
        self.path = Path(root or BOT_DIR) / f"{self.id}.db"
        kwargs = {}
        if price_fn:
            kwargs["price_fn"] = price_fn
        if clock:
            kwargs["clock"] = clock
        fresh = not self.path.exists()
        self.book = PaperBook(self.path, **kwargs)
        with self._db() as db:
            db.executescript(SCHEMA)
        if fresh or self.meta("started") is None:
            self.book.reset(float(cfg["capital"]))
            self.set_meta("started", self.book._today())
        # Guardrails sized to the bot: room for one position plus a margin, and a daily loss stop.
        self.book.set_limits(max_trade_pct=min(100.0, 125.0 / cfg["maxPositions"]),
                             daily_loss_limit=cfg["capital"] * cfg.get("dailyLossLimitPct", 5) / 100)

    # -- storage
    def _db(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return _Closing(conn)

    def meta(self, key: str) -> str | None:
        with self._db() as db:
            row = db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
            return row["value"] if row else None

    def set_meta(self, key: str, value: str) -> None:
        with self._db() as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, value))

    def decisions(self, status: str | None = None, limit: int = 200) -> list[dict]:
        with self._db() as db:
            q = "SELECT * FROM decisions" + (" WHERE status = ?" if status else "") + " ORDER BY id DESC LIMIT ?"
            return [dict(r) for r in db.execute(q, ((status, limit) if status else (limit,)))]

    def _decide(self, session: str, symbol: str, action: str, reason: str, status: str, detail: str = "") -> None:
        ts = self.book._ts()
        with self._db() as db:
            db.execute("INSERT INTO decisions (session, symbol, action, reason, status, detail, created_at, updated_at)"
                       " VALUES (?,?,?,?,?,?,?,?)", (session, symbol, action, reason, status, detail, ts, ts))

    def _update(self, did: int, status: str, detail: str, order_id: int | None = None) -> None:
        with self._db() as db:
            db.execute("UPDATE decisions SET status = ?, detail = ?, order_id = ?, updated_at = ? WHERE id = ?",
                       (status, detail, order_id, self.book._ts(), did))

    def holdings(self) -> dict[str, int]:
        with self.book._db() as db:
            return {r["symbol"]: r["qty"] for r in db.execute("SELECT symbol, qty FROM positions")}

    # -- 15:40: read the close, queue tomorrow's orders
    def scan(self, session: str, events: dict[str, tuple[str, str] | None]) -> None:
        """events: {symbol: (action, reason) or None} from `session`'s close. Runs once per session."""
        last = self.meta("last_scan")
        if last and last >= session:
            return
        held = self.holdings()
        sells = {s: e for s, e in events.items() if e and e[0] == "SELL" and s in held}
        min_hold = self.cfg["params"].get("minHoldDays") if self.cfg["rule"] == "ml" else None
        if min_hold and sells:  # model exits wait for the minimum holding time (stop-losses don't)
            bought = {}
            for f in self.book.fills():
                if f["side"] == "BUY":
                    bought[f["symbol"]] = max(bought.get(f["symbol"], ""), f["ts"][:10])
            sells = {s: e for s, e in sells.items()
                     if s not in bought or (date.fromisoformat(session) - date.fromisoformat(bought[s])).days >= min_hold}
        for sym, e in sorted(sells.items()):
            self._decide(session, sym, "SELL", e[1], "queued")
        free = self.cfg["maxPositions"] - (len(held) - len(sells))
        # Highest model score first when there is one; otherwise (and for ties) A to Z, so the same
        # data always gives the same trades.
        buys = sorted(((s, e) for s, e in events.items() if e and e[0] == "BUY" and s not in held),
                      key=lambda x: (-(x[1][2] if len(x[1]) > 2 else 0), x[0]))
        for n, (sym, e) in enumerate(buys):
            why = e[1]
            if n < free:
                self._decide(session, sym, "BUY", why, "queued")
            else:
                self._decide(session, sym, "BUY", why, "skipped",
                             f"No free slot (max {self.cfg['maxPositions']} positions)")
        self.set_meta("last_scan", session)

    # -- 09:30: act on the queue
    def open_session(self) -> None:
        today = self.book._today()
        if not is_market_open(self.book.clock()) or self.meta("last_open") == today:
            return
        queued = sorted(self.decisions("queued"), key=lambda d: (d["action"] != "SELL", d["id"]))  # sells first
        for d in queued:
            sym = d["symbol"]
            try:
                if d["action"] == "SELL":
                    self._sell(d)
                else:
                    self._buy(d)
            except Exception as e:  # e.g. no price for a symbol today; keep going with the rest
                self._update(d["id"], "rejected", f"Error: {e}")
        self.set_meta("last_open", today)

    def _sell(self, d: dict) -> None:
        qty = self.holdings().get(d["symbol"], 0)
        if not qty:
            return self._update(d["id"], "skipped", "Already sold (stop-loss hit first)")
        for o in self.book.orders("open"):
            if o["symbol"] == d["symbol"]:
                self.book.cancel_order(o["id"])
        o = self.book.place_order(d["symbol"], "SELL", qty, note=f"[{self.id}] {d['reason']}")
        self._update(d["id"], "placed" if o["status"] == "filled" else "rejected", o["reason"], o["id"])

    def _buy(self, d: dict) -> None:
        sym = d["symbol"]
        if sym in self.holdings():
            return self._update(d["id"], "skipped", "Already holding it")
        equity = self.book.portfolio()["equity"]
        price = self.book.price_fn(sym)
        qty = int(equity / self.cfg["maxPositions"] // (price * 1.002))
        if qty <= 0:
            return self._update(d["id"], "skipped", "Position size is less than one share")
        o = self.book.place_order(sym, "BUY", qty, note=f"[{self.id}] {d['reason']}")
        if o["status"] != "filled":
            return self._update(d["id"], "rejected", o["reason"], o["id"])
        fill = next(f for f in self.book.fills() if f["order_id"] == o["id"])
        stop = round(fill["price"] * (1 - self.cfg["stopLossPct"] / 100), 2)
        self.book.place_order(sym, "SELL", qty, type="SL", trigger_price=stop,
                              note=f"[{self.id}] Stop-loss {self.cfg['stopLossPct']:g}% below ₹{fill['price']:,.2f}")
        self._update(d["id"], "placed", f"{o['reason']}; stop-loss at ₹{stop:,.2f}", o["id"])

    # -- during the day
    def check_stops(self) -> None:
        self.book.process()

    # -- reading
    def summary(self, closes_fn=None) -> dict:
        p = self.book.portfolio()
        t = self.book.trade_stats()
        out = {"id": self.id, "name": self.cfg["name"], "rule": self.cfg["rule"],
               "ruleName": rule_name(self.cfg["rule"]), "params": self.cfg["params"],
               "stopLossPct": self.cfg["stopLossPct"], "maxPositions": self.cfg["maxPositions"],
               "started": self.meta("started"), "lastScan": self.meta("last_scan"), "lastOpen": self.meta("last_open"),
               "equity": p["equity"], "startCash": p["startCash"],
               "returnPct": round((p["equity"] - p["startCash"]) / p["startCash"] * 100, 2),
               "positions": p["positions"], "trades": t, "queued": len(self.decisions("queued"))}
        if self.cfg["rule"] == "ml":
            from . import ml
            out["model"] = ml.info()
        if closes_fn:
            try:
                curve = self.book.equity_curve(closes_fn)
                out["curve"] = curve
                last = curve["points"][-1]
                out["niftyPct"] = (round((last["benchmark"] - p["startCash"]) / p["startCash"] * 100, 2)
                                   if last.get("benchmark") else None)
                out["maxDrawdownPct"] = curve["maxDrawdownPct"]
            except Exception as e:
                out["curveError"] = str(e)
        return out


class _Closing:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self.conn

    def __exit__(self, exc, *_):
        if exc is None:
            self.conn.commit()
        self.conn.close()


# ---- the same bot over past prices ---------------------------------------------------------

def simulate(cfg: dict, bars_by_symbol: dict[str, list[dict]], start: str, end: str,
             benchmark: list[dict] | None = None, model: dict | None = None) -> dict:
    """Run the bot's own decision code day by day over history (open, stops, close scan),
    on a throwaway account. bars need "o","h","l","c" and must include warm-up days before start."""
    if cfg["rule"] == "ml" and model is None:  # train only on what was known before the start
        from . import ml
        p = {**ml.DEFAULT_PARAMS, **cfg["params"]}
        model = ml.train(ml.frame(bars_by_symbol, p["horizon"]),
                         through=(date.fromisoformat(start) - timedelta(days=1)).isoformat(),
                         kind=p["kind"], horizon=p["horizon"])
    events = bot_events(cfg, bars_by_symbol, model, since=start)
    by_day = {s: {b["d"]: b for b in bars} for s, bars in bars_by_symbol.items()}
    days = sorted({b["d"] for bars in bars_by_symbol.values() for b in bars if start <= b["d"] <= end})
    if len(days) < 20:
        raise backtest.BacktestError("Not enough history for that range")

    state = {"day": days[0], "mode": "open", "t": datetime.combine(date.fromisoformat(days[0]), time(9, 30), IST)}
    last_close: dict[str, float] = {}

    def price(sym: str) -> float:
        bar = by_day.get(sym, {}).get(state["day"])
        if not bar:
            if sym not in last_close:
                raise LookupError(f"No price for {sym} on {state['day']}")
            return last_close[sym]
        if state["mode"] == "open":
            return bar["o"]
        if state["mode"] == "stops":
            trig = state["stops"].get(sym)
            return min(bar["o"], trig) if trig and bar["l"] <= trig else bar["c"]
        return bar["c"]

    with tempfile.TemporaryDirectory() as tmp:
        bot = Bot(cfg, root=Path(tmp), price_fn=price, clock=lambda: state["t"])
        curve = []
        for day in days:
            d = date.fromisoformat(day)
            state.update(day=day, mode="open", t=datetime.combine(d, time(9, 30), IST))
            bot.open_session()
            state.update(mode="stops", t=datetime.combine(d, time(14, 0), IST),
                         stops={o["symbol"]: o["trigger_price"] for o in bot.book.orders("open") if o["type"] == "SL"})
            bot.check_stops()
            state.update(mode="close", t=datetime.combine(d, time(15, 40), IST))
            for s, bars in by_day.items():
                if day in bars:
                    last_close[s] = bars[day]["c"]
            bot.scan(day, {s: ev.get(day) for s, ev in events.items() if day in by_day[s]})
            curve.append({"d": day, "equity": bot.book.portfolio()["equity"]})
        stats = bot.book.trade_stats()

    cap = float(cfg["capital"])
    if benchmark:
        bc = {b["d"]: b["c"] for b in benchmark}
        base, last = None, None
        for pt in curve:
            last = bc.get(pt["d"], last)
            base = base or last
            pt["benchmark"] = round(cap * last / base, 2) if base and last else None
    final = curve[-1]
    return {"from": days[0], "to": days[-1], "curve": curve, "trades": stats,
            "returnPct": round((final["equity"] - cap) / cap * 100, 2),
            "niftyPct": round((final["benchmark"] - cap) / cap * 100, 2) if final.get("benchmark") else None,
            "maxDrawdownPct": max_drawdown_pct([p["equity"] for p in curve])}


def history(symbols: list[str], start: str) -> dict[str, list[dict]]:
    """Daily OHLC bars from `start` to today for many symbols, in one yfinance request."""
    import yfinance as yf
    df = yf.download(symbols, start=start, interval="1d", group_by="ticker", auto_adjust=True,
                     threads=True, progress=False)
    out = {}
    for sym in symbols:
        try:
            sub = (df[sym] if len(symbols) > 1 else df.droplevel(0, axis=1) if df.columns.nlevels > 1 else df)
            sub = sub.dropna(subset=["Open", "Close"])
            out[sym] = [{"d": i.strftime("%Y-%m-%d"), "o": round(float(r["Open"]), 2), "h": round(float(r["High"]), 2),
                         "l": round(float(r["Low"]), 2), "c": round(float(r["Close"]), 2),
                         "v": float(r["Volume"]) if r["Volume"] == r["Volume"] else 0.0} for i, r in sub.iterrows()]
        except (KeyError, ValueError):
            out[sym] = []
    return out


def backtest_bot(cfg: dict, bot_cfg: dict, years: int = 3) -> dict:
    """The bot's own code replayed over the last `years` years of real prices."""
    end = datetime.now(IST).date()
    start = end.replace(year=end.year - years)
    warm = (start - timedelta(days=warmup_days(bot_cfg))).isoformat()
    data = history(universe(cfg), warm)
    bench = history(["^NSEI"], start.isoformat())["^NSEI"]
    result = simulate(bot_cfg, data, start.isoformat(), end.isoformat(), benchmark=bench)
    result["ranAt"] = datetime.now(IST).isoformat(timespec="seconds")
    result["years"] = years
    path = BOT_DIR / f"{bot_cfg['id']}.backtest.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result), encoding="utf-8")
    return result


def saved_backtest(bot_id: str) -> dict | None:
    path = BOT_DIR / f"{bot_id}.backtest.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


# ---- "ready for real money?" scorecard -----------------------------------------------------

def scorecard(summary: dict, backtest_result: dict | None, marks: dict, today: str) -> list[dict]:
    """Pass / fail / not yet against YOUR pass marks. A measurement, not a recommendation."""
    t = summary["trades"]
    days = (date.fromisoformat(today) - date.fromisoformat(summary["started"])).days if summary.get("started") else 0
    items = [
        {"check": f"Running live on paper for at least {marks['minDays']} days",
         "value": f"{days} days", "ok": days >= marks["minDays"], "final": days >= marks["minDays"]},
        {"check": f"At least {marks['minTrades']} closed trades",
         "value": str(t["closedTrades"]), "ok": t["closedTrades"] >= marks["minTrades"],
         "final": t["closedTrades"] >= marks["minTrades"]},
    ]
    if marks.get("beatNifty"):
        n = summary.get("niftyPct")
        items.append({"check": "Beating the Nifty 50 since it started, after charges",
                      "value": "—" if n is None else f"{summary['returnPct']:+.2f}% vs {n:+.2f}%",
                      "ok": n is not None and summary["returnPct"] > n, "final": False})
    dd = summary.get("maxDrawdownPct")
    items.append({"check": f"Biggest drop from a peak under {marks['maxDrawdownPct']}%",
                  "value": "—" if dd is None else f"{dd:.1f}%",
                  "ok": dd is not None and dd < marks["maxDrawdownPct"], "final": False})
    live_wr, bt_wr = t.get("winRatePct"), (backtest_result or {}).get("trades", {}).get("winRatePct")
    items.append({"check": f"Live win rate within {marks['maxWinRateGap']} points of its backtest",
                  "value": ("run the backtest first" if bt_wr is None else
                            "no closed trades yet" if live_wr is None else f"{live_wr:.0f}% live vs {bt_wr:.0f}% backtest"),
                  "ok": live_wr is not None and bt_wr is not None and abs(live_wr - bt_wr) <= marks["maxWinRateGap"],
                  "final": False})
    for it in items:
        done = it["final"] or days >= marks["minDays"]  # judged only once the minimum time has passed
        it["status"] = ("pass" if done else "on track") if it["ok"] else ("fail" if done else "not yet")
    return items


# ---- the daily runner ------------------------------------------------------------------------

def _log(msg: str) -> None:
    print(f"{datetime.now(IST):%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def _fetch(cfg: dict) -> dict[str, list[dict]]:
    """About 2 years of daily bars: enough for every bot's lookback, including the ML features."""
    return history(universe(cfg), (datetime.now(IST).date() - timedelta(days=730)).isoformat())


def scan_all(cfg: dict, bots: list[Bot], include_today: bool) -> str | None:
    """Scan the most recent finished session (today's, after the close; otherwise the last one).
    Returns the session date scanned."""
    today = datetime.now(IST).date().isoformat()
    data = _fetch(cfg)
    latest = max((b[-1]["d"] for b in data.values() if b and (include_today or b[-1]["d"] < today)), default=None)
    if include_today and latest != today:
        _log(f"Today's close isn't published yet (latest is {latest}); not scanning")
        return latest
    data = {s: [b for b in bars if include_today or b["d"] < today] for s, bars in data.items()}
    data = {s: b for s, b in data.items() if len(b) >= 2}
    session = max((b[-1]["d"] for b in data.values()), default=None)
    if not session:
        return latest
    for bot in bots:
        try:
            ev = bot_events(bot.cfg, data, since=session)
        except Exception as e:  # one bot failing (e.g. model training) must not stop the others
            _log(f"{bot.id}: scan failed: {e}")
            continue
        before = bot.meta("last_scan")
        bot.scan(session, {s: ev.get(s, {}).get(session) for s, b in data.items() if b[-1]["d"] == session})
        _log(f"{bot.id}: scanned {session}" + (" (already done)" if before == session else ""))
    return latest


def run_day(cfg: dict | None = None) -> None:
    """Run one trading day. Safe to start late or run twice: every step happens once per day."""
    cfg = cfg or load_config()
    bots = [Bot(b) for b in cfg["bots"]]
    now = datetime.now(IST)
    if now.weekday() >= 5:
        return _log("Weekend: nothing to do")

    def wait_until(t: time) -> None:
        while datetime.now(IST).time() < t:
            _time.sleep(20)

    # 1. Catch up: make sure last session's close was scanned (e.g. the laptop was off at 15:40).
    if now.time() < time(15, 35):
        scan_all(cfg, bots, include_today=False)

        # 2. Open: wait until today's prices are showing, then act on the queue.
        wait_until(time(9, 30))
        from . import market
        for _ in range(30):
            try:
                if market.get_quote("^NSEI")["asOf"] == datetime.now(IST).date().isoformat():
                    break
            except Exception:
                pass
            market._quote_cache.clear()
            _time.sleep(60)
        for bot in bots:
            bot.open_session()
            _log(f"{bot.id}: open done, holding {len(bot.holdings())}")

        # 3. Stops every 5 minutes.
        while datetime.now(IST).time() < time(15, 30):
            for bot in bots:
                try:
                    bot.check_stops()
                except Exception as e:
                    _log(f"{bot.id}: stop check failed: {e}")
            market._quote_cache.clear()
            _time.sleep(300)

    # 4. After the close: scan today's close and queue tomorrow's orders.
    wait_until(time(15, 40))
    today = datetime.now(IST).date().isoformat()
    for _ in range(12):  # Yahoo can take a while to publish the close: retry for up to an hour
        if scan_all(cfg, bots, include_today=True) == today:
            break
        _time.sleep(300)
    collect_news(cfg)
    _log("Day finished")


def collect_news(cfg: dict) -> None:
    """Save today's headlines for every stock, building the news history a sentiment model will need."""
    from . import newsdb
    try:
        r = newsdb.collect(universe(cfg))
        _log(f"news: {r['new']} new headlines ({r['total']} saved in all, {r['failed']} stocks failed)")
    except Exception as e:
        _log(f"news: collection failed: {e}")


def main(argv: list[str] | None = None) -> None:
    import sys
    args = argv if argv is not None else sys.argv[1:]
    cmd = args[0] if args else "day"
    cfg = load_config()
    if cmd == "day":
        run_day(cfg)
    elif cmd == "scan":
        scan_all(cfg, [Bot(b) for b in cfg["bots"]], include_today=datetime.now(IST).time() >= time(15, 35))
    elif cmd == "news":
        collect_news(cfg)
    elif cmd == "evaluate-ml":
        from . import ml
        base = next(b for b in cfg["bots"] if b["rule"] == "ml")
        ml.evaluate(universe(cfg), history, simulate, base, lambda s: history(["^NSEI"], s)["^NSEI"], log=_log)
    elif cmd == "train-ml":
        from . import ml
        base = next(b for b in cfg["bots"] if b["rule"] == "ml")
        m = ml.live_model(universe(cfg), base["params"], history, force=True)
        _log(f"ml: trained {m['kind']} on {m['rows']} rows through {m['through']}")
    else:
        print("Usage: python -m backend.bots [day|scan|news|evaluate-ml|train-ml]")


if __name__ == "__main__":
    main()
