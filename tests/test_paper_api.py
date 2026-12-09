"""Paper trading API tests: fake prices and clock, no network."""
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from backend import app as app_module
from backend.paper import IST, PaperBook

PRICES = {"TCS.NS": 1000.0}


@pytest.fixture
def client(tmp_path, monkeypatch):
    clock = lambda: datetime(2026, 12, 7, 11, 0, tzinfo=IST)  # Monday, market open
    book = PaperBook(tmp_path / "paper.db", price_fn=lambda s: PRICES[s], clock=clock)
    monkeypatch.setattr(app_module, "book", book)

    def fake_quote(sym):
        if sym not in PRICES:
            raise LookupError(f"No data for {sym}")
        return {"price": PRICES[sym]}
    monkeypatch.setattr(app_module.market, "get_quote", fake_quote)
    return TestClient(app_module.app)


def test_buy_then_portfolio(client):
    r = client.post("/api/paper/orders", json={"symbol": "tcs", "side": "BUY", "qty": 3, "note": "test"})
    assert r.status_code == 200 and r.json()["status"] == "filled"
    p = client.get("/api/paper/portfolio").json()
    assert p["paper"] is True
    assert p["positions"][0]["symbol"] == "TCS.NS" and p["positions"][0]["qty"] == 3


def test_rejected_order_is_200_with_reason(client):
    r = client.post("/api/paper/orders", json={"symbol": "TCS", "side": "SELL", "qty": 1})
    assert r.status_code == 200
    assert r.json()["status"] == "rejected" and r.json()["reason"]


def test_bad_input_is_400_or_422(client):
    assert client.post("/api/paper/orders", json={"symbol": "TCS", "side": "BUY", "qty": 0}).status_code == 422
    assert client.post("/api/paper/orders", json={"symbol": "TCS", "side": "BUY", "qty": 1,
                                                  "type": "LIMIT"}).status_code == 400
    assert client.post("/api/paper/orders", json={"symbol": "^NSEI", "side": "BUY", "qty": 1}).status_code == 400


def test_unknown_symbol_is_404(client):
    assert client.post("/api/paper/orders", json={"symbol": "NOPE", "side": "BUY", "qty": 1}).status_code == 404


def test_open_order_cancel(client):
    o = client.post("/api/paper/orders", json={"symbol": "TCS", "side": "BUY", "qty": 1,
                                               "type": "LIMIT", "limitPrice": 900}).json()
    assert [x["id"] for x in client.get("/api/paper/orders?status=open").json()] == [o["id"]]
    assert client.delete(f"/api/paper/orders/{o['id']}").json()["status"] == "cancelled"
    assert client.delete(f"/api/paper/orders/{o['id']}").status_code == 400
    assert client.delete("/api/paper/orders/999").status_code == 404


def test_limits_and_reset(client):
    p = client.put("/api/paper/limits", json={"maxTradePct": 50, "dailyLossLimit": 5000}).json()
    assert p["maxTradePct"] == 50 and p["dailyLossLimit"] == 5000
    assert client.put("/api/paper/limits", json={"maxTradePct": 150}).status_code == 400
    client.post("/api/paper/orders", json={"symbol": "TCS", "side": "BUY", "qty": 1})
    p = client.post("/api/paper/reset", json={"startCash": 200000}).json()
    assert p["cash"] == 200000 and p["positions"] == []


def test_stats_endpoint(client, monkeypatch):
    monkeypatch.setattr(app_module.market, "daily_closes",
                        lambda s, start: [("2026-12-07", 20000.0 if s == "^NSEI" else 1000.0)])
    client.post("/api/paper/orders", json={"symbol": "TCS", "side": "BUY", "qty": 2})
    r = client.get("/api/paper/stats").json()
    assert r["trades"]["closedTrades"] == 0
    assert r["curve"]["points"][0]["d"] == "2026-12-07"


def test_stats_endpoint_survives_history_failure(client, monkeypatch):
    def boom(s, start):
        raise RuntimeError("offline")
    monkeypatch.setattr(app_module.market, "daily_closes", boom)
    r = client.get("/api/paper/stats").json()
    assert r["curve"] is None and "offline" in r["curveError"]
    assert r["trades"]["closedTrades"] == 0


def test_backtest_endpoint(client, monkeypatch):
    from datetime import date, timedelta
    d0 = date(2025, 1, 1)
    bars = [{"d": (d0 + timedelta(days=i)).isoformat(), "o": 100 + i, "h": 101 + i, "l": 99 + i, "c": 100 + i}
            for i in range(120)]
    monkeypatch.setattr(app_module.market, "daily_bars", lambda s, a, b: bars)
    body = {"symbol": "tcs", "rule": "sma_cross", "params": {"fast": 5, "slow": 10},
            "start": "2025-02-01", "end": "2025-04-30"}
    r = client.post("/api/backtest", json=body)
    assert r.status_code == 200
    j = r.json()
    assert j["symbol"] == "TCS.NS" and j["from"] == "2025-02-01" and j["summary"]["buyHoldPct"] > 0
    assert client.post("/api/backtest", json={**body, "params": {"fast": 10, "slow": 5}}).status_code == 400
    assert client.post("/api/backtest", json={**body, "start": "2025-05-01"}).status_code == 400
    assert client.post("/api/backtest", json={**body, "symbol": "^NSEI"}).status_code == 400
    assert client.get("/api/backtest/rules").json()["rsi"]["params"]["period"]["default"] == 14
