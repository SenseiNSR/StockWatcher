"""Fact-only screen tests with synthetic bars, no network."""
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from backend import app as app_module
from backend import screen


def bars(closes, vols=None, last_vol=None):
    d0 = date(2025, 1, 1)
    vols = vols or [1000] * len(closes)
    if last_vol is not None:
        vols = vols[:-1] + [last_vol]
    return [{"d": (d0 + timedelta(days=i)).isoformat(), "c": c, "h": c + 1, "l": c - 1, "v": v}
            for i, (c, v) in enumerate(zip(closes, vols))]


RISING = bars([100 + i * 0.5 for i in range(250)], last_vol=3000)   # near its high, heavy volume
FALLING = bars([300 - i for i in range(250)])                         # near its low, normal volume


def test_metrics():
    m = screen.metrics("UP.NS", RISING)
    assert m["price"] == 224.5 and m["volumeRatio"] == 3.0
    assert m["fromHighPct"] == pytest.approx((225.5 - 224.5) / 225.5 * 100, abs=0.01)
    assert m["vsSma50Pct"] > 0 and m["vsSma200Pct"] > 0 and m["rsi14"] == 100.0
    assert screen.metrics("X", bars([100])) is None


def test_short_history_leaves_long_averages_empty():
    m = screen.metrics("NEW.NS", bars([100 + i for i in range(30)]))
    assert m["vsSma50Pct"] is None and m["vsSma200Pct"] is None and m["volumeRatio"] == 1.0


def test_check_filters():
    assert screen.check_filters({"volRatioMin": 2, "rsiMax": None, "priceMin": ""}) == {"volRatioMin": 2}
    for bad in ({}, {"nope": 1}, {"vsSma50": "sideways"}, {"rsiMin": "high"}, {"nearHighPct": -1}):
        with pytest.raises(screen.ScreenError):
            screen.check_filters(bad)


def test_run_lists_matches_alphabetically_and_reports_missing():
    data = {"ZUP.NS": RISING, "AUP.NS": RISING, "DOWN.NS": FALLING, "GONE.NS": []}
    r = screen.run(list(data), {"volRatioMin": 2, "vsSma50": "above"}, lambda syms: data)
    assert [m["symbol"] for m in r["matches"]] == ["AUP.NS", "ZUP.NS"]
    assert r["checked"] == 3 and r["missing"] == ["GONE.NS"]


def test_unknown_value_never_matches():
    data = {"NEW.NS": bars([100 + i for i in range(30)])}
    assert screen.run(["NEW.NS"], {"vsSma200": "above"}, lambda s: data)["matches"] == []


def test_near_low_and_side_below():
    data = {"DOWN.NS": FALLING, "UP.NS": RISING}
    r = screen.run(list(data), {"nearLowPct": 5, "vsSma200": "below"}, lambda s: data)
    assert [m["symbol"] for m in r["matches"]] == ["DOWN.NS"]


def test_limits():
    with pytest.raises(screen.ScreenError):
        screen.run([], {"rsiMin": 1}, lambda s: {})
    with pytest.raises(screen.ScreenError):
        screen.run([f"S{i}.NS" for i in range(101)], {"rsiMin": 1}, lambda s: {})


def test_api(monkeypatch):
    data = {"TCS.NS": RISING, "INFY.NS": FALLING}
    monkeypatch.setattr(app_module.screen, "fetch_bars", lambda syms: {s: data.get(s, []) for s in syms})
    c = TestClient(app_module.app)
    r = c.post("/api/screen", json={"universe": "custom", "symbols": ["tcs", "infy", "TCS", "^NSEI"],
                                    "filters": {"nearHighPct": 2}})
    assert r.status_code == 200
    j = r.json()
    assert j["checked"] == 2 and [m["symbol"] for m in j["matches"]] == ["TCS.NS"]
    assert c.post("/api/screen", json={"universe": "custom", "symbols": ["tcs"], "filters": {}}).status_code == 400
    assert c.post("/api/screen", json={"universe": "mars", "filters": {"rsiMin": 1}}).status_code == 400
    n50 = c.post("/api/screen", json={"universe": "nifty50", "filters": {"rsiMin": 0}}).json()
    assert n50["checked"] + len(n50["missing"]) == 50
    assert "nearHighPct" in c.get("/api/screen/filters").json()["filters"]
