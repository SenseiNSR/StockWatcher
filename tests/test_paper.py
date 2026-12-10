"""Paper engine tests with made-up prices and a fake clock (no network)."""
from datetime import datetime

import pytest

from backend.paper import IST, SLIPPAGE, OrderError, PaperBook, charges_for, is_market_open


class Clock:
    def __init__(self, dt):
        self.dt = dt

    def __call__(self):
        return self.dt


def ist(y, m, d, hh, mm):
    return datetime(y, m, d, hh, mm, tzinfo=IST)


MON_11AM = ist(2026, 12, 7, 11, 0)  # Monday, market open


@pytest.fixture
def env(tmp_path):
    prices = {"TCS.NS": 1000.0, "INFY.NS": 500.0}
    clock = Clock(MON_11AM)
    book = PaperBook(tmp_path / "paper.db", price_fn=lambda s: prices[s], clock=clock)
    return book, prices, clock


def test_market_hours():
    assert is_market_open(ist(2026, 12, 7, 9, 15))
    assert not is_market_open(ist(2026, 12, 7, 9, 14))
    assert not is_market_open(ist(2026, 12, 7, 15, 30))
    assert not is_market_open(ist(2026, 12, 5, 11, 0))  # Saturday


def test_charges_delivery_buy():
    # ₹1,00,000 delivery buy: STT 100 + stamp 15 + exchange 2.97 + SEBI 0.10 + GST 0.55
    assert charges_for("BUY", "delivery", 100, 1000) == pytest.approx(118.62, abs=0.01)


def test_charges_intraday_brokerage_capped():
    # 0.03% of ₹1,00,000 = ₹30, capped at ₹20
    sell = charges_for("SELL", "intraday", 100, 1000)
    assert sell == pytest.approx(20 + 25 + 2.97 + 0.10 + (20 + 2.97 + 0.10) * 0.18, abs=0.01)


def test_market_buy_fills_with_slippage_and_charges(env):
    book, _, _ = env
    order = book.place_order("TCS.NS", "BUY", 10, note="testing")
    assert order["status"] == "filled"
    fill = book.fills()[0]
    assert fill["price"] == pytest.approx(1000 * (1 + SLIPPAGE))
    p = book.portfolio()
    assert p["cash"] == pytest.approx(1_000_000 - 10 * fill["price"] - fill["charges"])
    assert p["positions"][0]["qty"] == 10


def test_round_trip_pnl_is_net_of_both_legs(env):
    book, prices, _ = env
    book.place_order("TCS.NS", "BUY", 10)
    prices["TCS.NS"] = 1100.0
    book.place_order("TCS.NS", "SELL", 10)
    buy, sell = reversed(book.fills())
    expected = (sell["price"] - buy["price"]) * 10 - buy["charges"] - sell["charges"]
    assert sell["pnl"] == pytest.approx(expected, abs=0.01)
    p = book.portfolio()
    assert p["positions"] == []
    assert p["equity"] == pytest.approx(1_000_000 + expected, abs=0.01)


def test_partial_sell_splits_buy_charges(env):
    book, _, _ = env
    book.place_order("TCS.NS", "BUY", 10)
    buy_fee = book.fills()[0]["charges"]
    book.place_order("TCS.NS", "SELL", 4)
    sell = book.fills()[0]
    assert sell["pnl"] == pytest.approx(
        (sell["price"] - book.fills()[1]["price"]) * 4 - sell["charges"] - buy_fee * 0.4, abs=0.01)
    assert book.portfolio()["positions"][0]["qty"] == 6


def test_cannot_sell_more_than_held(env):
    book, _, _ = env
    order = book.place_order("TCS.NS", "SELL", 1)
    assert order["status"] == "rejected"
    assert "hold 0" in order["reason"]


def test_market_order_rejected_when_closed(env):
    book, _, clock = env
    clock.dt = ist(2026, 12, 5, 11, 0)  # Saturday
    order = book.place_order("TCS.NS", "BUY", 1)
    assert order["status"] == "rejected"
    assert "closed" in order["reason"]


def test_invalid_input_raises(env):
    book, _, _ = env
    for kwargs in ({"qty": 0}, {"qty": 1.5}, {"side": "HOLD"}, {"type": "LIMIT"}, {"type": "SL"}):
        args = {"symbol": "TCS.NS", "side": "BUY", "qty": 1, **kwargs}
        with pytest.raises(OrderError):
            book.place_order(**args)


def test_per_trade_limit(env):
    book, _, _ = env  # default 20% of ₹10L = ₹2L
    order = book.place_order("TCS.NS", "BUY", 250)  # ₹2.5L
    assert order["status"] == "rejected"
    assert "per-trade limit" in order["reason"]


def test_not_enough_cash(env):
    book, _, _ = env
    book.set_limits(max_trade_pct=100)
    order = book.place_order("TCS.NS", "BUY", 1000)  # ₹10L + charges > cash
    assert order["status"] == "rejected"
    assert "Not enough cash" in order["reason"]


def test_daily_loss_limit_blocks_buys_but_not_sells(env):
    book, prices, _ = env
    book.set_limits(daily_loss_limit=1000)
    book.place_order("TCS.NS", "BUY", 20)
    book.place_order("INFY.NS", "BUY", 10)
    prices["TCS.NS"] = 900.0
    book.place_order("TCS.NS", "SELL", 20)  # loses ~₹2,000
    assert book.today_pnl() < -1000
    blocked = book.place_order("TCS.NS", "BUY", 1)
    assert blocked["status"] == "rejected" and "Daily loss limit" in blocked["reason"]
    assert book.place_order("INFY.NS", "SELL", 10)["status"] == "filled"


def test_limit_buy_waits_then_fills_at_market_price(env):
    book, prices, _ = env
    order = book.place_order("TCS.NS", "BUY", 5, type="LIMIT", limit_price=950)
    assert order["status"] == "open"
    book.process()
    assert book.orders("open")
    prices["TCS.NS"] = 940.0
    book.process()
    assert book.orders("filled")[0]["id"] == order["id"]
    assert book.fills()[0]["price"] == 940.0  # better than the limit, no slippage


def test_stop_loss_sell_triggers(env):
    book, prices, _ = env
    book.place_order("TCS.NS", "BUY", 5)
    book.place_order("TCS.NS", "SELL", 5, type="SL", trigger_price=950)
    prices["TCS.NS"] = 960.0
    book.process()
    assert len(book.orders("open")) == 1
    prices["TCS.NS"] = 945.0
    book.process()
    assert book.orders("open") == []
    assert book.fills()[0]["price"] == pytest.approx(945 * (1 - SLIPPAGE), abs=0.01)


def test_cancel_order(env):
    book, _, _ = env
    order = book.place_order("TCS.NS", "BUY", 5, type="LIMIT", limit_price=900)
    assert book.cancel_order(order["id"])["status"] == "cancelled"
    with pytest.raises(OrderError):
        book.cancel_order(order["id"])


def test_intraday_square_off_at_1520(env):
    book, _, clock = env
    book.place_order("TCS.NS", "BUY", 5, product="intraday")
    book.place_order("INFY.NS", "BUY", 5, product="delivery")
    pending = book.place_order("INFY.NS", "BUY", 5, type="LIMIT", limit_price=1, product="intraday")
    clock.dt = ist(2026, 12, 7, 15, 20)
    p = book.portfolio()
    assert [x["product"] for x in p["positions"]] == ["delivery"]
    assert "square-off" in book.orders("filled")[0]["note"]
    cancelled = [o for o in book.orders("cancelled") if o["id"] == pending["id"]]
    assert cancelled and "15:20" in cancelled[0]["reason"]


def test_stale_intraday_position_closed_next_day(env):
    book, _, clock = env
    book.place_order("TCS.NS", "BUY", 5, product="intraday")
    clock.dt = ist(2026, 12, 8, 8, 0)  # next morning, before open
    assert book.portfolio()["positions"] == []
    assert "earlier day" in book.orders("filled")[0]["note"]


def test_no_intraday_orders_after_1520(env):
    book, _, clock = env
    clock.dt = ist(2026, 12, 7, 15, 25)
    order = book.place_order("TCS.NS", "BUY", 1, product="intraday")
    assert order["status"] == "rejected"


def test_reset(env):
    book, _, _ = env
    book.place_order("TCS.NS", "BUY", 5)
    book.reset(500_000)
    p = book.portfolio()
    assert p["cash"] == 500_000 and p["positions"] == [] and book.orders() == []


# ---- phase 3: journal stats -------------------------------------------------------------

from backend.paper import max_drawdown_pct  # noqa: E402


def test_max_drawdown():
    assert max_drawdown_pct([]) == 0
    assert max_drawdown_pct([100, 110, 120]) == 0
    assert max_drawdown_pct([100, 120, 90, 130, 117]) == 25.0  # 120 -> 90


def test_trade_stats_empty(env):
    book, _, _ = env
    s = book.trade_stats()
    assert s["closedTrades"] == 0 and s["winRatePct"] is None and s["profitFactor"] is None


def test_trade_stats(env):
    book, prices, _ = env
    book.place_order("TCS.NS", "BUY", 10, note="win")
    prices["TCS.NS"] = 1100.0
    book.place_order("TCS.NS", "SELL", 10)
    book.place_order("INFY.NS", "BUY", 10)
    prices["INFY.NS"] = 450.0
    book.place_order("INFY.NS", "SELL", 10)
    pnls = [f["pnl"] for f in reversed(book.fills()) if f["side"] == "SELL"]
    s = book.trade_stats()
    assert s["closedTrades"] == 2 and s["wins"] == 1 and s["losses"] == 1
    assert s["winRatePct"] == 50.0
    assert s["avgWin"] == pytest.approx(pnls[0]) and s["avgLoss"] == pytest.approx(pnls[1])
    assert s["avgPerTrade"] == pytest.approx(sum(pnls) / 2, abs=0.01)
    assert s["profitFactor"] == pytest.approx(pnls[0] / -pnls[1], abs=0.01)
    assert s["filledOrders"] == 4 and s["filledWithNote"] == 1


def test_sell_order_carries_pnl(env):
    book, prices, _ = env
    book.place_order("TCS.NS", "BUY", 10)
    prices["TCS.NS"] = 1100.0
    sell = book.place_order("TCS.NS", "SELL", 10)
    orders = {o["id"]: o for o in book.orders()}
    assert orders[sell["id"]]["pnl"] == pytest.approx(book.fills()[0]["pnl"])
    assert all(o["pnl"] is None for o in orders.values() if o["side"] == "BUY")


def test_equity_curve_rebuilt_from_fills(env):
    book, prices, clock = env  # account created Mon 7 Dec
    history = {
        "^NSEI": [("2026-12-07", 20000.0), ("2026-12-08", 20200.0), ("2026-12-09", 19800.0)],
        "TCS.NS": [("2026-12-07", 1000.0), ("2026-12-08", 1050.0), ("2026-12-09", 980.0)],
    }
    book.place_order("TCS.NS", "BUY", 100)  # Mon, ~₹1,00,050 + charges
    buy = book.fills()[0]
    clock.dt = ist(2026, 12, 9, 12, 0)       # Wed
    curve = book.equity_curve(lambda s, start: history[s])
    pts = curve["points"]
    assert [p["d"] for p in pts] == ["2026-12-07", "2026-12-08", "2026-12-09"]
    cash = 1_000_000 - 100 * buy["price"] - buy["charges"]
    assert pts[1]["equity"] == pytest.approx(cash + 100 * 1050, abs=0.01)
    assert pts[2]["equity"] == pytest.approx(cash + 100 * 980, abs=0.01)
    assert pts[0]["benchmark"] == 1_000_000 and pts[2]["benchmark"] == pytest.approx(990_000)
    peak = pts[1]["equity"]
    assert curve["maxDrawdownPct"] == pytest.approx((peak - pts[2]["equity"]) / peak * 100, abs=0.01)


def test_equity_curve_adds_today_without_bar(env):
    book, _, _ = env
    curve = book.equity_curve(lambda s, start: [])
    assert [p["d"] for p in curve["points"]] == ["2026-12-07"]
    assert curve["points"][0]["equity"] == 1_000_000 and curve["points"][0]["benchmark"] is None


def test_quote_skips_bar_without_close(monkeypatch):
    import pandas as pd
    from backend import market
    idx = pd.to_datetime(["2026-12-08", "2026-12-09", "2026-12-10"])
    hist = pd.DataFrame({"Open": [1, 2, 3.0], "High": [1, 2, 3.0], "Low": [1, 2, 3.0],
                         "Close": [100.0, 110.0, float("nan")], "Volume": [1, 1, 1]}, index=idx)

    class T:
        def __init__(self, s): pass
        def history(self, **kw): return hist

    monkeypatch.setattr(market.yf, "Ticker", T)
    monkeypatch.setattr(market, "company_name", lambda s: s)
    market._quote_cache.clear()
    q = market.get_quote("ZZZ.NS")
    market._quote_cache.clear()
    assert q["price"] == 110.0 and q["asOf"] == "2026-12-09"
