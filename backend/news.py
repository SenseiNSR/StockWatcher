"""Company news from the Google News RSS search feed (India edition). No API key needed."""
from __future__ import annotations

import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

_NEWS_TTL = 600  # seconds
_cache: dict[str, tuple[float, list[dict]]] = {}

# Quote pages, price "predictions" and stock tips carry no news about why a price moved.
_JUNK = re.compile(
    r"(share price$|stock price(,| -|$)|live (nse|price|share)|price quote|quote(,| and| &) history|"
    r"stock analysis$|price prediction|key levels|stocks? to buy|which one to buy|buy or sell|"
    r"rated (strong )?(buy|sell|hold)|competitors -|stop-?loss|what (should you|to) do with|"
    r"क्या करें|खरीदें|बेचें|stock tips?|share tips?)",
    re.I,
)
_STOP = {"of", "and", "the", "&"}


def aliases(company: str, ticker: str) -> list[str]:
    """Names a headline might use: 'Tata Consultancy Services' -> ['tata consultancy services', 'tcs']."""
    names = {company.lower()}
    base = ticker.split(".")[0].lower()
    first_word = company.lower().split()[0] if company else ""
    # Ticker alone is only safe when it isn't just the company's first word ('RELIANCE' also matches
    # Reliance Worldwide, Reliance Power...).
    if len(base) >= 3 and base != first_word and not base.isdigit():
        names.add(base)
    acronym = "".join(w[0] for w in company.lower().split() if w not in _STOP)
    if len(acronym) >= 3:
        names.add(acronym)
    return sorted(names, key=len, reverse=True)


def _strip_source(title: str, source: str) -> str:
    suffix = f" - {source}"
    return title[: -len(suffix)] if source and title.endswith(suffix) else title


def get_news(company: str, ticker: str, limit: int = 15) -> list[dict]:
    key = f"{company}|{ticker}"
    now = time.time()
    if key in _cache and now - _cache[key][0] < _NEWS_TTL:
        return _cache[key][1]

    names = aliases(company, ticker)
    query = " OR ".join(f'"{n}"' for n in names) + " when:14d"
    url = "https://news.google.com/rss/search?" + urllib.parse.urlencode(
        {"q": query, "hl": "en-IN", "gl": "IN", "ceid": "IN:en"}
    )
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 StockWatcher"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        root = ET.fromstring(resp.read())

    patterns = [re.compile(rf"\b{re.escape(n)}\b", re.I) for n in names]
    items, seen = [], set()
    for item in root.iter("item"):
        source_el = item.find("source")
        source = source_el.text if source_el is not None else ""
        title = _strip_source(item.findtext("title") or "", source)
        if source in ("YouTube", "Instagram") or _JUNK.search(title) or not any(p.search(title) for p in patterns):
            continue
        norm = re.sub(r"\W+", " ", title.lower())[:60]
        if norm in seen:  # same story syndicated by several outlets
            continue
        seen.add(norm)
        pub = item.findtext("pubDate") or ""
        try:
            published = parsedate_to_datetime(pub).isoformat()
        except (TypeError, ValueError):
            published = None
        items.append({"title": title, "url": item.findtext("link"), "source": source, "published": published})

    items.sort(key=lambda x: x["published"] or "", reverse=True)
    items = items[:limit]
    _cache[key] = (now, items)
    return items
