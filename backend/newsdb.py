"""Daily news archive for the Nifty 50, so a sentiment model has history to learn from later.

Google News only returns recent headlines, so history has to be built up day by day. The bot runner
calls collect() after each close; each headline is stored once (by link) with the date it was first seen.
"""
from __future__ import annotations

import sqlite3
import time
from datetime import datetime
from pathlib import Path

from . import news
from .paper import IST

DB = Path(__file__).resolve().parent.parent / "data" / "news.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS headlines (
    url TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    title TEXT NOT NULL,
    source TEXT,
    published TEXT,
    first_seen TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS headlines_symbol_day ON headlines (symbol, published);
CREATE TABLE IF NOT EXISTS names (symbol TEXT PRIMARY KEY, name TEXT NOT NULL);
"""


def _db(path: Path | None = None) -> sqlite3.Connection:
    path = path or DB
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def _name(conn: sqlite3.Connection, symbol: str) -> str:
    row = conn.execute("SELECT name FROM names WHERE symbol = ?", (symbol,)).fetchone()
    if row:
        return row["name"]
    from . import market
    name = market.company_name(symbol)
    if name and name != symbol.split(".")[0]:  # only cache real names, retry lookups that failed
        conn.execute("INSERT OR REPLACE INTO names VALUES (?, ?)", (symbol, name))
    return name


def collect(symbols: list[str], path: Path | None = None, fetch=None, pause: float = 1.0) -> dict:
    """Fetch the latest headlines for each symbol and store new ones. Returns counts."""
    fetch = fetch or (lambda name, sym: news.get_news(name, sym, limit=50))
    now = datetime.now(IST).isoformat(timespec="seconds")
    new = failed = 0
    conn = _db(path)
    try:
        for i, sym in enumerate(symbols):
            try:
                items = fetch(_name(conn, sym), sym)
            except Exception:
                failed += 1
                continue
            for it in items:
                if not it.get("url"):
                    continue
                cur = conn.execute("INSERT OR IGNORE INTO headlines VALUES (?, ?, ?, ?, ?, ?)",
                                   (it["url"], sym, it["title"], it.get("source"), it.get("published"), now))
                new += cur.rowcount
            conn.commit()
            if pause and i < len(symbols) - 1:
                time.sleep(pause)  # be polite to Google News
        total = conn.execute("SELECT COUNT(*) FROM headlines").fetchone()[0]
    finally:
        conn.close()
    return {"new": new, "failed": failed, "total": total}


def stats(path: Path | None = None) -> dict:
    p = path or DB
    if not p.exists():
        return {"total": 0, "stocks": 0, "since": None, "days": 0}
    conn = _db(p)
    try:
        r = conn.execute("SELECT COUNT(*) n, COUNT(DISTINCT symbol) s, MIN(first_seen) f, "
                         "COUNT(DISTINCT substr(first_seen, 1, 10)) d FROM headlines").fetchone()
        return {"total": r["n"], "stocks": r["s"], "since": r["f"][:10] if r["f"] else None, "days": r["d"]}
    finally:
        conn.close()
