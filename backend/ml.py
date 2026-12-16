"""Bot #4's brain: a machine-learning model that scores Nifty 50 stocks from price and volume. PAPER ONLY.

The question it answers each evening, per stock: "will this stock beat the typical Nifty 50 stock over
the next `horizon` trading days, measured from tomorrow's open?" Comparing with the day's median stock
(not with zero) makes the label about the stock, not about whether the whole market went up.

Honesty rules built in:
- Features for day t use only bars up to and including day t's close.
- The label starts at the NEXT day's open, which is when the bot can actually trade.
- A model trained "through" a date only sees rows whose label window has fully ended by that date,
  so nothing from the test period leaks into training.
- `evaluate()` picks settings on a validation year and touches the test years exactly once.

News sentiment is not used yet: free news has no history to train on. backend/newsdb.py is collecting it.
"""
from __future__ import annotations

import json
import pickle
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from . import backtest

FEATURES = ["ret1", "ret5", "ret20", "ret60", "sma20", "sma50", "sma200", "rsi14", "vol20", "vratio",
            "hi252", "lo252", "range", "gap", "mkt_ret20", "mkt_breadth", "rel_ret20"]
FEATURE_TEXT = {
    "ret5": "5-day return", "ret20": "20-day return", "ret60": "60-day return", "sma50": "vs 50-day average",
    "sma200": "vs 200-day average", "rsi14": "RSI", "vratio": "volume vs 20-day average", "hi252": "from 1-year high",
}
# Hold a rolling "top N" portfolio: buy the day's top N, sell once a stock falls out of the top `exitRank`
# (or its chance drops below sellBelow), but not before `minHoldDays` calendar days, matching the
# model's 10-day question and avoiding churn on day-to-day noise.
DEFAULT_PARAMS = {"kind": "logit", "horizon": 10, "topN": 5, "buyAbove": 0.52, "sellBelow": 0.45,
                  "exitRank": 15, "minHoldDays": 14}
MODEL_PATH = Path(__file__).resolve().parent.parent / "data" / "bots" / "ml_model.pkl"
REPORT_PATH = Path(__file__).resolve().parent.parent / "data" / "bots" / "ml_report.json"
RETRAIN_DAYS = 30
WARMUP_YEARS = 8  # history a backtest trains on before its start date


# ---- features ----------------------------------------------------------------------------------

def _one(symbol: str, bars: list[dict], horizon: int) -> pd.DataFrame:
    df = pd.DataFrame(bars)
    c, o = df["c"].astype(float), df["o"].astype(float)
    f = pd.DataFrame({"d": df["d"], "symbol": symbol})
    r = c.pct_change()
    f["ret1"] = r
    for n in (5, 20, 60):
        f[f"ret{n}"] = c / c.shift(n) - 1
    for n in (20, 50, 200):
        f[f"sma{n}"] = c / c.rolling(n).mean() - 1
    f["rsi14"] = pd.Series(backtest.rsi(c.tolist(), 14), dtype="float64")
    f["vol20"] = r.rolling(20).std()
    if "v" in df and df["v"].fillna(0).gt(0).any():
        v = df["v"].astype(float).replace(0, np.nan)
        f["vratio"] = v / v.rolling(20).mean()
    else:
        f["vratio"] = np.nan
    f["hi252"] = c / c.rolling(252, min_periods=120).max() - 1
    f["lo252"] = c / c.rolling(252, min_periods=120).min() - 1
    f["range"] = (df["h"] - df["l"]) / c
    f["gap"] = o / c.shift() - 1
    f["fwd"] = o.shift(-(1 + horizon)) / o.shift(-1) - 1   # tomorrow's open -> open `horizon` days later
    f["label_end"] = df["d"].shift(-(1 + horizon))           # the day the label is known
    f["close"] = c
    return f


def frame(bars_by_symbol: dict[str, list[dict]], horizon: int = 10) -> pd.DataFrame:
    """One row per (stock, day): features, plus the forward return and label where known."""
    parts = [_one(s, b, horizon) for s, b in bars_by_symbol.items() if b and len(b) > 60]
    if not parts:
        return pd.DataFrame(columns=["d", "symbol", *FEATURES, "fwd", "label"])
    df = pd.concat(parts, ignore_index=True)
    g = df.groupby("d")
    df["mkt_ret20"] = g["ret20"].transform("mean")
    df["mkt_breadth"] = g["sma200"].transform(lambda x: (x > 0).mean())
    df["rel_ret20"] = df["ret20"] - df["mkt_ret20"]
    df["label"] = (df["fwd"] > g["fwd"].transform("median")).astype(float)
    df.loc[df["fwd"].isna(), "label"] = np.nan
    return df


# ---- models ------------------------------------------------------------------------------------

def _make(kind: str):
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    if kind == "logit":
        return make_pipeline(SimpleImputer(strategy="median"), StandardScaler(), LogisticRegression(alpha=20.0, max_iter=500))
    if kind == "gbm":
        return HistGradientBoostingClassifier(max_depth=3, learning_rate=0.04, max_iter=250, min_samples_leaf=400,
                                              l2_regularization=1.0, random_state=7)
    raise ValueError(f"Unknown model kind '{kind}'")


def train(df: pd.DataFrame, through: str, kind: str = "logit", horizon: int = 10) -> dict:
    """Fit on rows whose label is fully known by `through` (no peeking past it)."""
    rows = df[df["label"].notna() & (df["label_end"] <= through)].dropna(subset=["ret20"])
    if len(rows) < 2000:
        raise backtest.BacktestError("Not enough history to train the model")
    clf = _make(kind).fit(rows[FEATURES].to_numpy(), rows["label"].to_numpy())
    return {"clf": clf, "kind": kind, "horizon": horizon, "through": through, "rows": int(len(rows)),
            "from": str(rows["d"].min()), "trainedAt": datetime.now().isoformat(timespec="seconds")}


def score(model: dict, df: pd.DataFrame) -> pd.DataFrame:
    out = df.dropna(subset=["ret20"]).copy()
    out["p"] = model["clf"].predict_proba(out[FEATURES].to_numpy())[:, 1]
    return out


def _why_buy(row, p: float, horizon: int) -> str:
    bits = [f"20-day return {row.ret20:+.1%}", f"RSI {row.rsi14:.0f}" if row.rsi14 == row.rsi14 else None,
            f"{row.hi252:+.1%} from 1-year high" if row.hi252 == row.hi252 else None]
    return (f"Model: {p:.0%} chance of beating the typical Nifty 50 stock over the next {horizon} days ("
            + ", ".join(b for b in bits if b) + ")")


def events(model: dict, params: dict, bars_by_symbol: dict[str, list[dict]],
           since: str | None = None) -> dict[str, dict[str, tuple]]:
    """{symbol: {date: (BUY|SELL, reason, score)}}. BUY = among the day's top N and above buyAbove;
    SELL = score fell below sellBelow (the bot only acts on SELL for stocks it holds)."""
    p = {**DEFAULT_PARAMS, **(params or {})}
    df = frame(bars_by_symbol, model["horizon"])
    if since:
        df = df[df["d"] >= since]
    s = score(model, df)
    s["rank"] = s.groupby("d")["p"].rank(ascending=False, method="first")
    out: dict[str, dict[str, tuple]] = {}
    for row in s.itertuples(index=False):
        if row.rank <= p["topN"] and row.p >= p["buyAbove"]:
            ev = ("BUY", _why_buy(row, row.p, model["horizon"]), float(row.p))
        elif row.p < p["sellBelow"]:
            ev = ("SELL", f"Model's chance fell to {row.p:.0%}, below {p['sellBelow']:.0%}", float(row.p))
        elif row.rank > p["exitRank"]:
            ev = ("SELL", f"Dropped to #{row.rank:.0f} in the model's ranking (sells below #{p['exitRank']})", float(row.p))
        else:
            continue
        out.setdefault(row.symbol, {})[row.d] = ev
    return out


# ---- the live model: retrained monthly on everything known so far ----------------------------

def load() -> dict | None:
    if MODEL_PATH.exists():
        with MODEL_PATH.open("rb") as fh:
            return pickle.load(fh)
    return None


def live_model(symbols: list[str], params: dict, history_fn, force: bool = False) -> dict:
    p = {**DEFAULT_PARAMS, **(params or {})}
    m = load()
    fresh = m and m["kind"] == p["kind"] and m["horizon"] == p["horizon"] and \
        (datetime.now() - datetime.fromisoformat(m["trainedAt"])).days < RETRAIN_DAYS
    if fresh and not force:
        return m
    start = (date.today() - timedelta(days=365 * 12)).isoformat()
    df = frame(history_fn(symbols, start), p["horizon"])
    m = train(df, through=date.today().isoformat(), kind=p["kind"], horizon=p["horizon"])
    MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    with MODEL_PATH.open("wb") as fh:
        pickle.dump(m, fh)
    return m


def info() -> dict | None:
    m = load()
    out = {k: m[k] for k in ("kind", "horizon", "through", "rows", "from", "trainedAt")} if m else {}
    if REPORT_PATH.exists():
        out["report"] = json.loads(REPORT_PATH.read_text(encoding="utf-8"))
    robust = REPORT_PATH.with_name("ml_robustness.json")  # same bot started on several dates
    if robust.exists():
        out["robustness"] = json.loads(robust.read_text(encoding="utf-8"))
    return out or None


# ---- honest evaluation: choose on validation, judge once on test ------------------------------

def metrics(scored: pd.DataFrame, top_n: int = 5) -> dict:
    from sklearn.metrics import roc_auc_score
    s = scored.dropna(subset=["label"])
    if s.empty or s["label"].nunique() < 2:
        return {}
    s = s.assign(rank=s.groupby("d")["p"].rank(ascending=False, method="first"))
    top = s[s["rank"] <= top_n].groupby("d")["fwd"].mean()
    allm = s.groupby("d")["fwd"].mean()
    return {"rows": int(len(s)), "auc": round(float(roc_auc_score(s["label"], s["p"])), 4),
            "accuracy": round(float(((s["p"] >= 0.5) == (s["label"] == 1)).mean()), 4),
            "topNFwdPct": round(float(top.mean() * 100), 3), "allFwdPct": round(float(allm.mean() * 100), 3),
            "topBeatsAllPct": round(float((top > allm.reindex(top.index)).mean() * 100), 1)}


def evaluate(symbols: list[str], history_fn, simulate_fn, bot_base: dict, bench_fn,
             val_start: str = "2023-01-01", test_start: str = "2024-01-01", log=print) -> dict:
    """Train on years before `val_start`, choose settings on the validation year, then run the chosen
    bot once on the test years (never seen during training or tuning)."""
    data = history_fn(symbols, "2013-01-01")
    today = date.today().isoformat()
    bench = bench_fn(val_start)
    grid = [{"kind": k, "exitRank": x} for k in ("logit", "gbm") for x in (10, 20)]
    val_end = (date.fromisoformat(test_start) - timedelta(days=1)).isoformat()
    results = []
    for g in grid:
        params = {**DEFAULT_PARAMS, **g}
        df = frame(data, params["horizon"])
        m = train(df, through=(date.fromisoformat(val_start) - timedelta(days=1)).isoformat(), kind=g["kind"])
        mt = metrics(score(m, df[(df["d"] >= val_start) & (df["d"] <= val_end)]))
        sim = simulate_fn({**bot_base, "params": params}, data, val_start, val_end, bench, m)
        results.append({"params": params, "model": mt, "bot": {k: sim[k] for k in ("returnPct", "niftyPct", "maxDrawdownPct")},
                        "trades": sim["trades"]["closedTrades"], "winRatePct": sim["trades"]["winRatePct"]})
        log(f"validation {g}: AUC {mt.get('auc')}  bot {sim['returnPct']:+.2f}% vs Nifty {sim['niftyPct']:+.2f}%")
    # Return minus half the worst drop; configs with under 20 closed trades are too few to judge.
    best = max(results, key=lambda r: (r["trades"] >= 20, r["bot"]["returnPct"] - 0.5 * r["bot"]["maxDrawdownPct"]))
    params = best["params"]
    df = frame(data, params["horizon"])
    m = train(df, through=(date.fromisoformat(test_start) - timedelta(days=1)).isoformat(), kind=params["kind"])
    mt = metrics(score(m, df[df["d"] >= test_start]))
    sim = simulate_fn({**bot_base, "params": params}, data, test_start, today, bench_fn(test_start), m)
    log(f"TEST {params}: AUC {mt.get('auc')}  bot {sim['returnPct']:+.2f}% vs Nifty {sim['niftyPct']:+.2f}%")
    report = {"ranAt": datetime.now().isoformat(timespec="seconds"), "trainFrom": "2013-01-01",
              "validation": {"from": val_start, "to": val_end, "results": results},
              "chosen": params,
              "test": {"from": test_start, "to": sim["to"], "model": mt,
                       "bot": {k: sim[k] for k in ("returnPct", "niftyPct", "maxDrawdownPct")},
                       "trades": sim["trades"]}}
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report
