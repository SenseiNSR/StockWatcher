"""Backtest ('time machine') tests with synthetic prices, no network."""
from datetime import date, timedelta

import pytest

from backend import backtest as bt
from backend.paper import SLIPPAGE, charges_for


def bars_from(closes, start="2025-01-01", opens=None, lows=None):
    d0 = date.fromisoformat(start)
    out = []
    for i, c in enumerate(closes):
        o = opens[i] if opens else c
        out.append({"d": (d0 + timedelta(days=i)).isoformat(), "o": o, "h": max(o, c),
                    "l": lows[i] if lows else min(o, c), "c": c})
    return out


def test_sma():
    assert bt.sma([1, 2, 3, 4], 2) == [None, 1.5, 2.5, 3.5]


def test_rsi_extremes():
    assert bt.rsi(list(range(1, 30)), 14)[-1] == 100.0
    assert bt.rsi(list(range(30, 1, -1)), 14)[-1] == pytest.approx(0.0)
    assert bt.rsi([1, 2, 3], 14) == [None, None, None]


def test_check_params():
    assert bt.check_params("sma_cross", {}) == {"fast": 20, "slow": 50}
    for rule, params in [("sma_cross", {"fast": 50, "slow": 20}), ("rsi", {"buyBelow": 70, "sellAbove": 30}),
                         ("breakout", {"entry": 1}), ("breakout", {"entry": 2.5}), ("nope", {})]:
        with pytest.raises(bt.BacktestError):
            bt.check_params(rule, params)


def test_breakout_signals_trade_next_open():
    # Flat at 100, jumps to 110 on day 5 (signal at that close), filled at day 6's open (=111).
    closes = [100] * 5 + [110, 111, 112, 113, 114] + [114] * 12
    opens = [100] * 6 + [111, 112, 113, 114] + [114] * 12
    r = bt.run(bars_from(closes, opens=opens), "breakout", {"entry": 3, "exit": 3}, capital=100_000)
    t = r["trades"][0]
    assert t["entryDate"] == "2025-01-07"  # day index 6
    assert t["entryPrice"] == pytest.approx(round(111 * (1 + SLIPPAGE), 2))
    assert t["open"] and t["reason"].startswith("Still open")
    assert r["summary"]["trades"] == 0  # still-open trades aren't counted as closed


def test_round_trip_pnl_and_charges():
    # Rise (buy signal) then fall (sell signal); check P&L is net of both legs' delivery charges.
    closes = [100] * 4 + [105, 106, 107] + [90, 89, 88] + [88] * 12
    r = bt.run(bars_from(closes), "breakout", {"entry": 3, "exit": 3}, capital=100_000)
    t = r["trades"][0]
    assert not t["open"]
    buy_fee = charges_for("BUY", "delivery", t["qty"], t["entryPrice"])
    sell_fee = charges_for("SELL", "delivery", t["qty"], t["exitPrice"])
    assert t["pnl"] == pytest.approx((t["exitPrice"] - t["entryPrice"]) * t["qty"] - buy_fee - sell_fee, abs=0.02)
    assert r["summary"]["finalValue"] == pytest.approx(100_000 + t["pnl"], abs=0.05)
    assert r["summary"]["trades"] == 1 and r["summary"]["winRatePct"] == 0.0


def test_stop_loss_exits_at_stop_or_gap_open():
    closes = [100] * 4 + [105] + [106, 104, 103] + [103] * 15
    lows = [100] * 4 + [105, 106, 95, 103] + [103] * 15   # day 6 dips to 95
    opens = [100] * 5 + [106, 104, 103] + [103] * 15
    r = bt.run(bars_from(closes, opens=opens, lows=lows), "breakout", {"entry": 3, "exit": 30},
               capital=100_000, stop_loss_pct=5)
    t = r["trades"][0]
    stop = t["entryPrice"] * 0.95
    assert t["reason"] == "Stop-loss 5%"
    assert t["exitPrice"] == pytest.approx(round(stop * (1 - SLIPPAGE), 2), abs=0.01)


def test_buy_hold_and_benchmark_curves():
    closes = [100 + i for i in range(30)]
    bars = bars_from(closes)
    bench = [{"d": b["d"], "c": 1000 + i * 10} for i, b in enumerate(bars)]
    r = bt.run(bars, "sma_cross", {"fast": 2, "slow": 3}, start=bars[5]["d"], capital=50_000, benchmark=bench)
    assert r["from"] == bars[5]["d"]
    assert r["curve"][0]["benchmark"] == 50_000
    assert r["summary"]["benchmarkPct"] == pytest.approx((1290 / 1050 - 1) * 100, abs=0.01)
    assert r["summary"]["buyHoldPct"] > 0


def test_not_enough_history():
    with pytest.raises(bt.BacktestError):
        bt.run(bars_from([100] * 10), "breakout", {"entry": 3, "exit": 3})


def test_no_lookahead_in_signals():
    # Changing a future price must not change earlier signals.
    closes = [100, 101, 99, 103, 98, 104, 97, 105, 96, 106, 95, 107, 94, 108] * 3
    base = bt.signals("rsi", {"period": 5, "buyBelow": 40, "sellAbove": 60}, closes)
    changed = closes[:-1] + [500]
    assert bt.signals("rsi", {"period": 5, "buyBelow": 40, "sellAbove": 60}, changed)[:-1] == base[:-1]
