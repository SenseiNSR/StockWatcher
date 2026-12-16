"""ML bot tests: synthetic prices, no network."""
import json
import math
from datetime import date, timedelta

import numpy as np
import pytest

from backend import bots, ml, newsdb


def series(n, seed, drift=0.0, start=date(2015, 1, 5)):
    rng = np.random.default_rng(seed)
    out, d, px = [], start, 100.0
    for i in range(n):
        while d.weekday() >= 5:
            d += timedelta(days=1)
        o = px * (1 + rng.normal(0, 0.004))
        px = o * (1 + drift + rng.normal(0, 0.015))
        out.append({"d": d.isoformat(), "o": round(o, 2), "h": round(max(o, px) * 1.005, 2),
                    "l": round(min(o, px) * 0.995, 2), "c": round(px, 2), "v": float(rng.integers(1e5, 2e5))})
        d += timedelta(days=1)
    return out


@pytest.fixture(scope="module")
def data():
    return {f"S{i:02d}.NS": series(900, i, drift=(i - 10) * 0.0002) for i in range(20)}


def test_features_use_only_the_past(data):
    sym = "S03.NS"
    full = ml.frame({sym: data[sym]})
    cut = ml.frame({sym: data[sym][:500]})
    day = data[sym][450]["d"]
    a = full[full["d"] == day][ml.FEATURES[:14]].to_numpy()
    b = cut[cut["d"] == day][ml.FEATURES[:14]].to_numpy()
    assert np.allclose(a, b, equal_nan=True)  # changing the future leaves today's features alone


def test_label_starts_at_next_open(data):
    bars = data["S01.NS"]
    f = ml.frame({"S01.NS": bars}, horizon=10)
    row = f.iloc[300]
    assert row["fwd"] == pytest.approx(bars[311]["o"] / bars[301]["o"] - 1)
    assert row["label_end"] == bars[311]["d"]
    assert math.isnan(f.iloc[-5]["fwd"])  # future not known yet


def test_training_never_sees_past_through(data):
    df = ml.frame(data)
    through = data["S00.NS"][600]["d"]
    m = ml.train(df, through=through, kind="logit")
    used = df[df["label"].notna() & (df["label_end"] <= through)].dropna(subset=["ret20"])
    assert m["rows"] == len(used) and used["label_end"].max() <= through


def test_events_pick_top_n_with_scores(data):
    df = ml.frame(data)
    m = ml.train(df, through=data["S00.NS"][700]["d"])
    ev = ml.events(m, {"topN": 3, "buyAbove": 0.0, "sellBelow": 0.0, "exitRank": 99}, data, since=data["S00.NS"][800]["d"])
    by_day = {}
    for s, days in ev.items():
        for d, e in days.items():
            assert e[0] == "BUY" and 0 <= e[2] <= 1 and "chance of beating" in e[1]
            by_day[d] = by_day.get(d, 0) + 1
    assert by_day and max(by_day.values()) == 3


def test_scan_buys_highest_score_first(tmp_path):
    bot = bots.Bot({"id": "m", "name": "M", "rule": "ml", "params": {}, "stopLossPct": 8, "maxPositions": 1,
                    "capital": 100_000}, root=tmp_path, price_fn=lambda s: 100.0)
    bot.scan("2026-12-07", {"AAA.NS": ("BUY", "a", 0.55), "ZZZ.NS": ("BUY", "z", 0.70)})
    d = {x["symbol"]: x["status"] for x in bot.decisions()}
    assert d == {"ZZZ.NS": "queued", "AAA.NS": "skipped"}


def test_simulate_ml_bot_trains_before_start(data):
    cfg = {"id": "m", "name": "M", "rule": "ml", "params": {"topN": 3, "buyAbove": 0.5, "sellBelow": 0.45},
           "stopLossPct": 8, "maxPositions": 3, "capital": 100_000}
    start = data["S00.NS"][760]["d"]
    r = bots.simulate(cfg, data, start, data["S00.NS"][-1]["d"])
    assert r["curve"][0]["equity"] == 100_000 and r["trades"]["filledOrders"] > 0


def test_config_adds_new_default_bots(tmp_path):
    path = tmp_path / "config.json"
    old = json.loads(json.dumps(bots.DEFAULT_CONFIG))
    old["bots"] = old["bots"][:3]
    path.write_text(json.dumps(old))
    assert [b["id"] for b in bots.load_config(path)["bots"]][-1] == "ml"
    old["removedBots"] = ["ml"]
    path.write_text(json.dumps(old))
    assert "ml" not in [b["id"] for b in bots.load_config(path)["bots"]]


def test_news_archive_stores_each_headline_once(tmp_path, monkeypatch):
    db = tmp_path / "news.db"
    monkeypatch.setattr(newsdb, "_name", lambda conn, s: s)
    items = [{"title": "TCS wins deal", "url": "u1", "source": "X", "published": "2026-12-10T10:00:00+05:30"},
             {"title": "TCS results", "url": "u2", "source": "Y", "published": None}]
    r = newsdb.collect(["TCS.NS"], path=db, fetch=lambda n, s: items, pause=0)
    assert r == {"new": 2, "failed": 0, "total": 2}
    r = newsdb.collect(["TCS.NS", "BAD.NS"], path=db, pause=0,
                       fetch=lambda n, s: items if s == "TCS.NS" else (_ for _ in ()).throw(OSError("down")))
    assert r == {"new": 0, "failed": 1, "total": 2}
    assert newsdb.stats(db)["stocks"] == 1


def test_model_exits_wait_for_min_hold(tmp_path):
    from datetime import datetime
    from backend.paper import IST
    now = {"t": datetime(2026, 12, 7, 15, 40, tzinfo=IST)}
    cfg = {"id": "m", "name": "M", "rule": "ml", "params": {"minHoldDays": 14}, "stopLossPct": 8,
           "maxPositions": 2, "capital": 100_000}
    bot = bots.Bot(cfg, root=tmp_path, price_fn=lambda s: 100.0, clock=lambda: now["t"])
    bot.scan("2026-12-07", {"AAA.NS": ("BUY", "a", 0.6)})
    now["t"] = datetime(2026, 12, 8, 9, 30, tzinfo=IST)
    bot.open_session()
    bot.scan("2026-12-10", {"AAA.NS": ("SELL", "dropped", 0.3)})
    assert not bot.decisions("queued")            # only 2 days held: ignored
    bot.scan("2026-12-22", {"AAA.NS": ("SELL", "dropped", 0.3)})
    assert bot.decisions("queued")[0]["action"] == "SELL"
