"""Bot tests: fake prices and clock, temp folders, no network."""
from datetime import date, datetime, timedelta

import pytest

from backend import bots
from backend.paper import IST


def cfg(**kw):
    base = {"id": "t", "name": "Test bot", "rule": "breakout", "params": {"entry": 3, "exit": 3},
            "stopLossPct": 10, "maxPositions": 2, "capital": 100_000, "dailyLossLimitPct": 5}
    return {**base, **kw}


class Env:
    def __init__(self, tmp_path, **kw):
        self.prices = {"AAA.NS": 100.0, "BBB.NS": 200.0, "CCC.NS": 50.0}
        self.now = datetime(2026, 12, 7, 15, 40, tzinfo=IST)  # Monday after the close
        self.bot = bots.Bot(cfg(**kw), root=tmp_path, price_fn=lambda s: self.prices[s], clock=lambda: self.now)

    def at(self, d, hh, mm=0):
        self.now = datetime(2026, 12, d, hh, mm, tzinfo=IST)


BUY = lambda why="test": ("BUY", why)
SELL = lambda why="test": ("SELL", why)


def test_rule_events_give_reasons():
    closes = [100, 100, 100, 110, 111, 90]
    bars = [{"d": f"2026-01-0{i + 1}", "c": c} for i, c in enumerate(closes)]
    ev = bots.rule_events("breakout", {"entry": 3, "exit": 3}, bars)
    assert ev["2026-01-04"][0] == "BUY" and "above the 3-day high of ₹100.00" in ev["2026-01-04"][1]
    assert ev["2026-01-06"][0] == "SELL" and "below the 3-day low" in ev["2026-01-06"][1]


def test_scan_queues_up_to_free_slots_a_to_z(tmp_path):
    e = Env(tmp_path)
    e.bot.scan("2026-12-07", {"CCC.NS": BUY(), "AAA.NS": BUY(), "BBB.NS": BUY()})
    d = {x["symbol"]: x for x in e.bot.decisions()}
    assert d["AAA.NS"]["status"] == "queued" and d["BBB.NS"]["status"] == "queued"
    assert d["CCC.NS"]["status"] == "skipped" and "No free slot" in d["CCC.NS"]["detail"]
    e.bot.scan("2026-12-07", {"CCC.NS": BUY()})  # same session again: ignored
    assert len(e.bot.decisions()) == 3


def test_open_places_buys_with_stop_losses(tmp_path):
    e = Env(tmp_path)
    e.bot.scan("2026-12-07", {"AAA.NS": BUY("why A")})
    e.at(8, 9, 30)
    e.bot.open_session()
    assert e.bot.holdings() == {"AAA.NS": 499}  # ₹1,00,000 / 2 slots / (₹100 + room for charges)
    stop = [o for o in e.bot.book.orders("open") if o["type"] == "SL"][0]
    fill = e.bot.book.fills()[0]
    assert stop["trigger_price"] == pytest.approx(round(fill["price"] * 0.9, 2))
    assert "why A" in e.bot.book.orders("filled")[0]["note"]
    assert e.bot.decisions()[0]["status"] == "placed"
    e.bot.open_session()  # twice in a day: no-op
    assert len(e.bot.book.fills()) == 1


def test_stop_loss_fires_and_rule_sell_then_skips(tmp_path):
    e = Env(tmp_path)
    e.bot.scan("2026-12-07", {"AAA.NS": BUY()})
    e.at(8, 9, 30)
    e.bot.open_session()
    e.at(8, 11)
    e.prices["AAA.NS"] = 85.0
    e.bot.check_stops()
    assert e.bot.holdings() == {}
    e.at(8, 15, 40)
    e.bot.scan("2026-12-08", {"AAA.NS": SELL()})  # rule sells something no longer held: nothing queued
    assert not e.bot.decisions("queued")


def test_rule_sell_cancels_stop_and_sells(tmp_path):
    e = Env(tmp_path)
    e.bot.scan("2026-12-07", {"AAA.NS": BUY()})
    e.at(8, 9, 30)
    e.bot.open_session()
    e.at(8, 15, 40)
    e.bot.scan("2026-12-08", {"AAA.NS": SELL("exit rule")})
    e.at(9, 9, 30)
    e.prices["AAA.NS"] = 120.0
    e.bot.open_session()
    assert e.bot.holdings() == {} and e.bot.book.orders("open") == []
    sells = [f for f in e.bot.book.fills() if f["side"] == "SELL"]
    assert len(sells) == 1 and sells[0]["pnl"] > 0


def test_open_does_nothing_when_market_closed(tmp_path):
    e = Env(tmp_path)
    e.bot.scan("2026-12-07", {"AAA.NS": BUY()})
    e.at(12, 11)  # Saturday
    e.bot.open_session()
    assert e.bot.holdings() == {} and e.bot.decisions("queued")


def bars(closes, start=date(2025, 1, 6)):
    out, d = [], start
    for c in closes:
        while d.weekday() >= 5:
            d += timedelta(days=1)
        out.append({"d": d.isoformat(), "o": c, "h": c * 1.01, "l": c * 0.99, "c": c})
        d += timedelta(days=1)
    return out


def test_simulate_runs_the_same_code_over_history():
    up = bars([100] * 10 + [100 + i * 2 for i in range(40)] + [180 - i * 3 for i in range(30)])
    flat = bars([50] * 80)
    r = bots.simulate(cfg(), {"UP.NS": up, "FLAT.NS": flat}, up[5]["d"], up[-1]["d"],
                      benchmark=[{"d": b["d"], "c": 1000} for b in up])
    assert r["trades"]["closedTrades"] >= 1
    assert len(r["curve"]) == len(up) - 5
    assert r["niftyPct"] == 0.0
    assert r["curve"][0]["equity"] == 100_000


def test_scorecard_statuses():
    s = {"started": "2026-01-01", "returnPct": 12.0, "niftyPct": 8.0, "maxDrawdownPct": 9.0,
         "trades": {"closedTrades": 40, "winRatePct": 50.0}}
    marks = bots.DEFAULT_CONFIG["scorecard"]
    card = bots.scorecard(s, {"trades": {"winRatePct": 55.0}}, marks, "2026-06-01")
    assert all(c["status"] == "pass" for c in card)
    young = {**s, "started": "2026-05-20", "returnPct": 1.0, "trades": {"closedTrades": 3, "winRatePct": None}}
    card = bots.scorecard(young, None, marks, "2026-06-01")
    status = {c["check"].split()[0]: c["status"] for c in card}
    assert status["Biggest"] == "on track"  # under the mark, but too early to judge
    assert [c["status"] for c in card if not c["check"].startswith("Biggest")] == ["not yet"] * 4


def test_config_created_with_three_bots(tmp_path):
    c = bots.load_config(tmp_path / "config.json")
    assert [b["id"] for b in c["bots"]] == ["crossover", "breakout", "rsi", "ml"]
    assert (tmp_path / "config.json").exists()


def test_bots_api(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from backend import app as app_module
    monkeypatch.setattr(bots, "BOT_DIR", tmp_path)
    monkeypatch.setattr(bots, "CONFIG", tmp_path / "config.json")
    monkeypatch.setattr(app_module.market, "daily_closes", lambda s, start: [])
    c = TestClient(app_module.app)
    r = c.get("/api/bots").json()
    assert [b["id"] for b in r["bots"]] == ["crossover", "breakout", "rsi", "ml"]
    assert r["bots"][0]["equity"] == 1_000_000 and r["bots"][0]["backtest"] is None
    d = c.get("/api/bots/rsi").json()
    assert d["decisions"] == [] and len(d["scorecardItems"]) == 5
    assert c.get("/api/bots/nope").status_code == 404
    marks = {"minDays": 60, "minTrades": 20, "beatNifty": True, "maxDrawdownPct": 12, "maxWinRateGap": 10}
    assert c.put("/api/bots/scorecard", json=marks).json()["minDays"] == 60
    assert bots.load_config()["scorecard"]["maxDrawdownPct"] == 12
    assert c.put("/api/bots/scorecard", json={**marks, "minDays": 0}).status_code == 422
