"""Paper trading: simulated orders, fills and P&L with practice money. No real orders, ever.

Every trade and every rule is the user's own choice. This module never picks stocks or
suggests trades; it only simulates what would have happened, including Indian charges.

Simplifications (v1):
- Long only: you can sell only what you hold (no short selling).
- Prices come from yfinance and can lag ~15 minutes, so fills are approximate.
- Market hours are Mon-Fri 09:15-15:30 IST; NSE holidays are not detected.
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from typing import Callable

IST = timezone(timedelta(hours=5, minutes=30))
MARKET_OPEN = time(9, 15)
MARKET_CLOSE = time(15, 30)
SQUARE_OFF = time(15, 20)  # intraday positions are closed automatically from this time

DEFAULT_CASH = 1_000_000.0  # ₹10,00,000
SLIPPAGE = 0.0005           # 0.05% against you on market and stop-loss fills

# Approximate equity charges in India (discount-broker style). Edit to match your broker.
# Percentages are fractions of turnover for that leg.
CHARGES = {
    "intraday": {"brokerage_pct": 0.0003, "brokerage_cap": 20.0,
                 "stt_buy": 0.0, "stt_sell": 0.00025, "stamp_buy": 0.00003},
    "delivery": {"brokerage_pct": 0.0, "brokerage_cap": 0.0,
                 "stt_buy": 0.001, "stt_sell": 0.001, "stamp_buy": 0.00015},
    "exchange": 0.0000297,  # NSE transaction charge
    "sebi": 0.000001,       # ₹10 per crore
    "gst": 0.18,            # on brokerage + exchange + SEBI fees
}

SIDES = ("BUY", "SELL")
TYPES = ("MARKET", "LIMIT", "SL")  # SL = stop-loss market order, fires at trigger_price
PRODUCTS = ("intraday", "delivery")

SCHEMA = """
CREATE TABLE IF NOT EXISTS account (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    start_cash REAL NOT NULL,
    cash REAL NOT NULL,
    max_trade_pct REAL NOT NULL DEFAULT 20,     -- max % of account value in one buy
    daily_loss_limit REAL NOT NULL DEFAULT 20000, -- ₹; new buys blocked once today's loss hits it
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL, side TEXT NOT NULL, qty INTEGER NOT NULL,
    type TEXT NOT NULL, product TEXT NOT NULL,
    limit_price REAL, trigger_price REAL,
    status TEXT NOT NULL,            -- open | filled | cancelled | rejected
    reason TEXT, note TEXT,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS positions (
    symbol TEXT NOT NULL, product TEXT NOT NULL,
    qty INTEGER NOT NULL, avg_price REAL NOT NULL,
    buy_charges REAL NOT NULL,       -- charges paid on the buys still held
    opened_at TEXT NOT NULL,
    PRIMARY KEY (symbol, product)
);
CREATE TABLE IF NOT EXISTS fills (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER, symbol TEXT NOT NULL, side TEXT NOT NULL, product TEXT NOT NULL,
    qty INTEGER NOT NULL, price REAL NOT NULL, charges REAL NOT NULL,
    pnl REAL NOT NULL DEFAULT 0,     -- net realised P&L (sells only), after both legs' charges
    ts TEXT NOT NULL
);
"""


class OrderError(ValueError):
    """Raised for an order that is invalid as entered (bad quantity, unknown type...)."""


def charges_for(side: str, product: str, qty: int, price: float) -> float:
    """Total charges for one fill, in ₹."""
    turnover = qty * price
    c = CHARGES[product]
    brokerage = min(turnover * c["brokerage_pct"], c["brokerage_cap"])
    stt = turnover * (c["stt_buy"] if side == "BUY" else c["stt_sell"])
    stamp = turnover * c["stamp_buy"] if side == "BUY" else 0.0
    exchange = turnover * CHARGES["exchange"]
    sebi = turnover * CHARGES["sebi"]
    gst = (brokerage + exchange + sebi) * CHARGES["gst"]
    return round(brokerage + stt + stamp + exchange + sebi + gst, 2)


def max_drawdown_pct(values: list[float]) -> float:
    """Biggest fall from a peak to a later low, as a % of that peak (0 if it never fell)."""
    peak, worst = None, 0.0
    for v in values:
        peak = v if peak is None or v > peak else peak
        if peak:
            worst = max(worst, (peak - v) / peak * 100)
    return round(worst, 2)


def is_market_open(now: datetime) -> bool:
    ist = now.astimezone(IST)
    return ist.weekday() < 5 and MARKET_OPEN <= ist.time() < MARKET_CLOSE


def _default_price(symbol: str) -> float:
    from . import market
    price = float(market.get_quote(symbol)["price"])
    if price != price or price <= 0:  # NaN or nonsense: never trade or value on it
        raise LookupError(f"No valid price for {symbol} right now")
    return price


def _now() -> datetime:
    return datetime.now(IST)


class PaperBook:
    """One practice account stored in SQLite. `price_fn` and `clock` are swappable for tests."""

    def __init__(self, db_path: str | Path,
                 price_fn: Callable[[str], float] = _default_price,
                 clock: Callable[[], datetime] = _now):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.price_fn = price_fn
        self.clock = clock
        self._lock = threading.RLock()
        with self._db() as db:
            db.executescript(SCHEMA)
            if not db.execute("SELECT 1 FROM account").fetchone():
                db.execute("INSERT INTO account (id, start_cash, cash, created_at) VALUES (1, ?, ?, ?)",
                           (DEFAULT_CASH, DEFAULT_CASH, self._ts()))

    # ---- plumbing -------------------------------------------------------------------------

    @contextmanager
    def _db(self):
        with self._lock:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def _ts(self) -> str:
        return self.clock().astimezone(IST).isoformat(timespec="seconds")

    def _today(self) -> str:
        return self.clock().astimezone(IST).date().isoformat()

    @staticmethod
    def _account(db) -> sqlite3.Row:
        return db.execute("SELECT * FROM account WHERE id = 1").fetchone()

    # ---- account --------------------------------------------------------------------------

    def reset(self, start_cash: float = DEFAULT_CASH) -> None:
        if start_cash <= 0:
            raise OrderError("Starting cash must be more than 0")
        with self._db() as db:
            for table in ("orders", "positions", "fills"):
                db.execute(f"DELETE FROM {table}")
            db.execute("UPDATE account SET start_cash = ?, cash = ?, created_at = ? WHERE id = 1",
                       (start_cash, start_cash, self._ts()))

    def set_limits(self, max_trade_pct: float | None = None,
                   daily_loss_limit: float | None = None) -> None:
        with self._db() as db:
            if max_trade_pct is not None:
                if not 0 < max_trade_pct <= 100:
                    raise OrderError("Max % per trade must be between 0 and 100")
                db.execute("UPDATE account SET max_trade_pct = ? WHERE id = 1", (max_trade_pct,))
            if daily_loss_limit is not None:
                if daily_loss_limit <= 0:
                    raise OrderError("Daily loss limit must be more than 0")
                db.execute("UPDATE account SET daily_loss_limit = ? WHERE id = 1", (daily_loss_limit,))

    def today_pnl(self, db=None) -> float:
        """Net realised P&L of today's sells, after charges."""
        if db is None:
            with self._db() as db:
                return self.today_pnl(db)
        row = db.execute("SELECT COALESCE(SUM(pnl), 0) FROM fills WHERE side = 'SELL' AND ts LIKE ?",
                         (self._today() + "%",)).fetchone()
        return round(row[0], 2)

    # ---- orders ---------------------------------------------------------------------------

    def place_order(self, symbol: str, side: str, qty: int, type: str = "MARKET",
                    product: str = "delivery", limit_price: float | None = None,
                    trigger_price: float | None = None, note: str = "") -> dict:
        """Record an order. Market orders fill now (if the market is open); others wait.

        Invalid input raises OrderError. Orders that are valid but not allowed right now
        (market closed, not enough cash, a guardrail) are stored as 'rejected' with a reason.
        """
        side, type, product = side.upper(), type.upper(), product.lower()
        if side not in SIDES:
            raise OrderError("Side must be BUY or SELL")
        if type not in TYPES:
            raise OrderError("Order type must be MARKET, LIMIT or SL")
        if product not in PRODUCTS:
            raise OrderError("Product must be intraday or delivery")
        if not isinstance(qty, int) or isinstance(qty, bool) or qty <= 0:
            raise OrderError("Quantity must be a whole number above 0")
        if type == "LIMIT" and not (limit_price and limit_price > 0):
            raise OrderError("A limit order needs a limit price above 0")
        if type == "SL" and not (trigger_price and trigger_price > 0):
            raise OrderError("A stop-loss order needs a trigger price above 0")

        with self._db() as db:
            now = self._ts()
            cur = db.execute(
                "INSERT INTO orders (symbol, side, qty, type, product, limit_price, trigger_price,"
                " status, note, created_at, updated_at) VALUES (?,?,?,?,?,?,?,'open',?,?,?)",
                (symbol, side, qty, type, product,
                 limit_price if type == "LIMIT" else None,
                 trigger_price if type == "SL" else None, note.strip()[:500], now, now))
            order = db.execute("SELECT * FROM orders WHERE id = ?", (cur.lastrowid,)).fetchone()

            reason = self._precheck(db, order)
            if reason:
                self._set_status(db, order["id"], "rejected", reason)
            elif type == "MARKET":
                self._fill(db, order, self.price_fn(symbol), slip=True)
            return dict(db.execute("SELECT * FROM orders WHERE id = ?", (order["id"],)).fetchone())

    def cancel_order(self, order_id: int) -> dict:
        with self._db() as db:
            order = db.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            if not order:
                raise LookupError(f"No order {order_id}")
            if order["status"] != "open":
                raise OrderError(f"Order {order_id} is already {order['status']}")
            self._set_status(db, order_id, "cancelled", "Cancelled by you")
            return dict(db.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone())

    def orders(self, status: str | None = None) -> list[dict]:
        """Orders, newest first. Filled sells carry `pnl`: their net realised P&L."""
        query = ("SELECT o.*, (SELECT SUM(f.pnl) FROM fills f WHERE f.order_id = o.id AND f.side = 'SELL')"
                 " AS pnl FROM orders o")
        with self._db() as db:
            if status:
                rows = db.execute(query + " WHERE o.status = ? ORDER BY o.id DESC", (status,))
            else:
                rows = db.execute(query + " ORDER BY o.id DESC")
            return [dict(r) for r in rows]

    def fills(self) -> list[dict]:
        with self._db() as db:
            return [dict(r) for r in db.execute("SELECT * FROM fills ORDER BY id DESC")]

    # ---- the simulation -------------------------------------------------------------------

    def process(self) -> None:
        """Fill waiting limit/stop-loss orders whose price was reached, and square off
        intraday positions at/after 15:20 or left over from an earlier day.
        Call this before reading the portfolio (the API does)."""
        now = self.clock().astimezone(IST)
        with self._db() as db:
            self._square_off(db, now)
            if not is_market_open(now):
                return
            for order in db.execute("SELECT * FROM orders WHERE status = 'open' ORDER BY id").fetchall():
                price = self.price_fn(order["symbol"])
                if order["type"] == "LIMIT":
                    hit = price <= order["limit_price"] if order["side"] == "BUY" else price >= order["limit_price"]
                    if hit:
                        self._fill(db, order, price, slip=False)
                elif order["type"] == "SL":
                    hit = price >= order["trigger_price"] if order["side"] == "BUY" else price <= order["trigger_price"]
                    if hit:
                        self._fill(db, order, price, slip=True)

    def _square_off(self, db, now: datetime) -> None:
        today = now.date().isoformat()
        after_cutoff = now.weekday() < 5 and now.time() >= SQUARE_OFF
        for pos in db.execute("SELECT * FROM positions WHERE product = 'intraday'").fetchall():
            stale = pos["opened_at"][:10] < today
            if not (after_cutoff or stale):
                continue
            ts = self._ts()
            cur = db.execute(
                "INSERT INTO orders (symbol, side, qty, type, product, status, note, created_at, updated_at)"
                " VALUES (?, 'SELL', ?, 'MARKET', 'intraday', 'open', ?, ?, ?)",
                (pos["symbol"], pos["qty"],
                 "Automatic intraday square-off" + (" (left open from an earlier day)" if stale else ""),
                 ts, ts))
            order = db.execute("SELECT * FROM orders WHERE id = ?", (cur.lastrowid,)).fetchone()
            self._fill(db, order, self.price_fn(pos["symbol"]), slip=True)
        if after_cutoff:
            db.execute("UPDATE orders SET status = 'cancelled', reason = 'Intraday orders end at 15:20',"
                       " updated_at = ? WHERE status = 'open' AND product = 'intraday'", (self._ts(),))

    def _precheck(self, db, order) -> str | None:
        """Reasons a valid order can't be accepted right now (None = OK)."""
        now = self.clock()
        if order["type"] == "MARKET" and not is_market_open(now):
            return "Market is closed (NSE: Mon-Fri 09:15-15:30 IST)"
        if order["product"] == "intraday" and now.astimezone(IST).time() >= SQUARE_OFF \
                and is_market_open(now):
            return "Intraday orders aren't accepted after 15:20"
        if order["side"] == "SELL":
            held = self._held(db, order["symbol"], order["product"])
            if order["qty"] > held:
                return f"You hold {held} {order['product']} shares of {order['symbol']}; can't sell {order['qty']}"
            return None
        # BUY guardrails
        acct = self._account(db)
        if self.today_pnl(db) <= -acct["daily_loss_limit"]:
            return f"Daily loss limit of ₹{acct['daily_loss_limit']:,.0f} reached; no new buys today"
        ref = order["limit_price"] or order["trigger_price"] or self.price_fn(order["symbol"])
        value = order["qty"] * ref
        equity = self._equity(db)
        cap = equity * acct["max_trade_pct"] / 100
        if value > cap:
            return f"₹{value:,.0f} is over your {acct['max_trade_pct']:g}% per-trade limit (₹{cap:,.0f})"
        return None

    def _fill(self, db, order, price: float, slip: bool) -> None:
        side, product, qty, sym = order["side"], order["product"], order["qty"], order["symbol"]
        if slip:
            price *= (1 + SLIPPAGE) if side == "BUY" else (1 - SLIPPAGE)
        price = round(price, 2)
        fee = charges_for(side, product, qty, price)
        acct = self._account(db)
        ts = self._ts()
        pos = db.execute("SELECT * FROM positions WHERE symbol = ? AND product = ?", (sym, product)).fetchone()

        if side == "BUY":
            cost = qty * price + fee
            if cost > acct["cash"]:
                self._set_status(db, order["id"], "rejected",
                                 f"Not enough cash: need ₹{cost:,.2f}, have ₹{acct['cash']:,.2f}")
                return
            if pos:
                new_qty = pos["qty"] + qty
                avg = (pos["qty"] * pos["avg_price"] + qty * price) / new_qty
                db.execute("UPDATE positions SET qty = ?, avg_price = ?, buy_charges = ?"
                           " WHERE symbol = ? AND product = ?",
                           (new_qty, round(avg, 4), pos["buy_charges"] + fee, sym, product))
            else:
                db.execute("INSERT INTO positions VALUES (?,?,?,?,?,?)", (sym, product, qty, price, fee, ts))
            db.execute("UPDATE account SET cash = cash - ? WHERE id = 1", (cost,))
            pnl = 0.0
        else:
            held = pos["qty"] if pos else 0
            if qty > held:  # position changed since the order was placed
                self._set_status(db, order["id"], "rejected", f"You hold only {held} shares now")
                return
            buy_fee_share = pos["buy_charges"] * qty / pos["qty"]
            pnl = round((price - pos["avg_price"]) * qty - fee - buy_fee_share, 2)
            if qty == pos["qty"]:
                db.execute("DELETE FROM positions WHERE symbol = ? AND product = ?", (sym, product))
            else:
                db.execute("UPDATE positions SET qty = ?, buy_charges = ? WHERE symbol = ? AND product = ?",
                           (pos["qty"] - qty, pos["buy_charges"] - buy_fee_share, sym, product))
            db.execute("UPDATE account SET cash = cash + ? WHERE id = 1", (qty * price - fee,))

        db.execute("INSERT INTO fills (order_id, symbol, side, product, qty, price, charges, pnl, ts)"
                   " VALUES (?,?,?,?,?,?,?,?,?)", (order["id"], sym, side, product, qty, price, fee, pnl, ts))
        self._set_status(db, order["id"], "filled", f"Filled {qty} @ ₹{price:,.2f}")

    def _set_status(self, db, order_id: int, status: str, reason: str) -> None:
        db.execute("UPDATE orders SET status = ?, reason = ?, updated_at = ? WHERE id = ?",
                   (status, reason, self._ts(), order_id))

    @staticmethod
    def _held(db, symbol: str, product: str) -> int:
        row = db.execute("SELECT qty FROM positions WHERE symbol = ? AND product = ?",
                         (symbol, product)).fetchone()
        return row["qty"] if row else 0

    def _equity(self, db) -> float:
        cash = self._account(db)["cash"]
        held = sum(p["qty"] * self.price_fn(p["symbol"])
                   for p in db.execute("SELECT symbol, qty FROM positions"))
        return cash + held

    # ---- journal stats --------------------------------------------------------------------

    def trade_stats(self) -> dict:
        """How your closed trades went. Each filled sell counts as one closed trade."""
        with self._db() as db:
            pnls = [r["pnl"] for r in db.execute("SELECT pnl FROM fills WHERE side = 'SELL' ORDER BY id")]
            charges = db.execute("SELECT COALESCE(SUM(charges), 0) FROM fills").fetchone()[0]
            noted = db.execute("SELECT COUNT(*), SUM(note != '') FROM orders WHERE status = 'filled'").fetchone()
        wins = [p for p in pnls if p > 0]
        losses = [p for p in pnls if p <= 0]
        n = len(pnls)
        avg = lambda xs: round(sum(xs) / len(xs), 2) if xs else None
        return {
            "closedTrades": n,
            "wins": len(wins),
            "losses": len(losses),
            "winRatePct": round(len(wins) / n * 100, 1) if n else None,
            "avgWin": avg(wins),
            "avgLoss": avg(losses),
            "avgPerTrade": avg(pnls),  # expectancy: what a typical trade made or lost, after charges
            "bestTrade": round(max(pnls), 2) if pnls else None,
            "worstTrade": round(min(pnls), 2) if pnls else None,
            # gross profit / gross loss; None when there are no losses yet (would be infinite)
            "profitFactor": round(sum(wins) / -sum(losses), 2) if losses and sum(losses) < 0 else None,
            "netRealised": round(sum(pnls), 2),
            "chargesPaid": round(charges, 2),
            "filledOrders": noted[0],
            "filledWithNote": noted[1] or 0,
        }

    def equity_curve(self, closes_fn: Callable[[str, str], list[tuple[str, float]]],
                     benchmark: str = "^NSEI") -> dict:
        """Account value at each daily close since the account started, next to the Nifty 50
        scaled to the same starting amount. Rebuilt from your fills and historical closes, so
        it is complete even for days the app wasn't open.

        closes_fn(symbol, start_date_iso) -> [(date_iso, close), ...] in date order.
        """
        with self._db() as db:
            acct = self._account(db)
            fills = [dict(r) for r in db.execute("SELECT * FROM fills ORDER BY id")]
        start = acct["created_at"][:10]
        today = self._today()

        bench = [(d, c) for d, c in closes_fn(benchmark, start) if start <= d <= today]
        closes = {s: closes_fn(s, start) for s in {f["symbol"] for f in fills}}
        days = [d for d, _ in bench] or sorted({d for rows in closes.values() for d, _ in rows if d >= start})
        if not days or days[-1] != today:
            days.append(today)  # include today even before the index has a bar for it

        def close_on(rows, day):
            last = None
            for d, c in rows:  # rows are in date order
                if d > day:
                    break
                last = c
            return last

        cash, held, fi, points = acct["start_cash"], {}, 0, []
        for day in days:
            while fi < len(fills) and fills[fi]["ts"][:10] <= day:
                f = fills[fi]
                gross = f["qty"] * f["price"]
                if f["side"] == "BUY":
                    cash -= gross + f["charges"]
                    held[f["symbol"]] = held.get(f["symbol"], 0) + f["qty"]
                else:
                    cash += gross - f["charges"]
                    held[f["symbol"]] -= f["qty"]
                fi += 1
            value = cash
            for sym, qty in held.items():
                if qty:
                    px = close_on(closes[sym], day)
                    if px is None:  # no close yet (e.g. bought today before data): use the fill price
                        px = next(f["price"] for f in reversed(fills) if f["symbol"] == sym)
                    value += qty * px
            points.append({"d": day, "equity": round(value, 2)})

        base = bench[0][1] if bench else None
        for p in points:
            b = close_on(bench, p["d"]) if bench else None
            p["benchmark"] = round(acct["start_cash"] * b / base, 2) if base and b else None

        return {"startCash": acct["start_cash"], "points": points,
                "maxDrawdownPct": max_drawdown_pct([p["equity"] for p in points])}

    # ---- reading --------------------------------------------------------------------------

    def portfolio(self) -> dict:
        self.process()
        with self._db() as db:
            acct = self._account(db)
            positions = []
            for p in db.execute("SELECT * FROM positions ORDER BY symbol, product"):
                ltp = self.price_fn(p["symbol"])
                unreal = (ltp - p["avg_price"]) * p["qty"] - p["buy_charges"]
                positions.append({
                    "symbol": p["symbol"], "product": p["product"], "qty": p["qty"],
                    "avgPrice": round(p["avg_price"], 2), "ltp": round(ltp, 2),
                    "value": round(ltp * p["qty"], 2),
                    "unrealisedPnl": round(unreal, 2),  # after buy charges already paid
                    "openedAt": p["opened_at"],
                })
            invested = sum(p["value"] for p in positions)
            totals = db.execute("SELECT COALESCE(SUM(pnl), 0) AS pnl, COALESCE(SUM(charges), 0) AS ch"
                                " FROM fills").fetchone()
            equity = acct["cash"] + invested
            return {
                "paper": True,  # practice money only
                "startCash": acct["start_cash"],
                "cash": round(acct["cash"], 2),
                "invested": round(invested, 2),
                "equity": round(equity, 2),
                "totalPnl": round(equity - acct["start_cash"], 2),
                "realisedPnl": round(totals["pnl"], 2),
                "todayPnl": self.today_pnl(db),
                "chargesPaid": round(totals["ch"], 2),
                "maxTradePct": acct["max_trade_pct"],
                "dailyLossLimit": acct["daily_loss_limit"],
                "marketOpen": is_market_open(self.clock()),
                "positions": positions,
            }
