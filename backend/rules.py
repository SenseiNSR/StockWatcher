"""Free, offline 'Explain this move': no AI, no API key.

Scores recent headlines by how recent they are, what kind of event they describe
(results, brokerage note, order win, regulatory action...) and whether their tone
matches the direction of the move, then compares the stock with the Nifty 50 and
checks volume to separate company-specific moves from market-wide ones.

It only describes news. It never says whether to buy or sell.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

BROKERS = (r"morgan stanley|goldman|jefferies|clsa|nomura|jp ?morgan|citi|bernstein|macquarie|motilal|"
           r"ubs|hsbc|bofa|kotak institutional|nuvama|emkay")

# (label, pattern, explains a cause?)  Order matters: the first match wins.
CATEGORIES = [
    ("brokerage note",
     rf"\b({BROKERS}|target price|price target|rating|brokerage|overweight|underweight|initiates? coverage|"
     r"(up|down)grades? (to|the stock)|focus list)\b", True),
    ("results / earnings",
     r"\b(q[1-4]|results?|earnings|quarter(ly)?|net profit|revenue|ebitda|margin|guidance)\b", True),
    ("sector or market-wide news",
     r"\b(nifty (it|bank|pharma|auto|metal|fmcg|energy|realty)|sector|(it|bank|banking|pharma|auto|metal) stocks|"
     r"sensex|repo rate|rate (hike|cut)|monetary policy|fii|budget)\b", True),
    ("deal or order",
     r"\b(order|contract|deal|acquisition|acquire[sd]?|merger|stake|partnership|ties? up|joint venture|wins?|bags?)\b", True),
    ("regulatory or legal news",
     r"\b(sebi|rbi|notice|penalty|fine[d]?|probe|investigation|raid|ban|court|lawsuit|fssai|cci|tax demand|gst)\b", True),
    ("corporate action",
     r"\b(dividend|buyback|bonus|split|rights issue|record date|ipo|listing|block deal|bulk deal|promoter)\b", True),
    ("management change",
     r"\b(ceo|cfo|chairman|resign(s|ed|ation)?|appoint(s|ed|ment)?|steps down)\b", True),
    # Reports of the move itself: they confirm it happened but rarely say why.
    ("market report",
     r"\b(shares?|stock)\b.*\b(rall(y|ies)|gains?|jumps?|surges?|falls?|drops?|slumps?|rises?|rose|climbs?|tumbles?|"
     r"plunges?|outperforms?|underperforms?)\b|\b(rallies|outperforms|underperforms)\b", False),
]
POSITIVE = (r"\b(surge[sd]?|soar[s]?|jump[s]?|rall(y|ies)|gain[s]?|rise[s]?|rose|climb[s]?|beat[s]?|record|"
            r"upgrade[sd]?|wins?|bags?|strong|boost[s]?|breakout|high)\b")
NEGATIVE = (r"\b(fall[s]?|fell|drop[s]?|slump[s]?|plunge[s]?|tumble[s]?|crash(es)?|decline[s]?|miss(es)?|weak|"
            r"downgrade[sd]?|cut[s]?|loss|probe|penalty|notice|concern[s]?|low)\b")

SIGNIFICANT_MOVE = 1.0  # % below which a move is treated as normal daily noise


def _hours_old(iso: str | None) -> float:
    if not iso:
        return 999.0
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        return 999.0
    return (datetime.now(timezone.utc) - dt).total_seconds() / 3600


def _analyse(item: dict, move: float) -> dict:
    title = item["title"].lower()
    category, causal = next(((n, c) for n, pat, c in CATEGORIES if re.search(pat, title)), (None, False))
    pos = len(re.findall(POSITIVE, title))
    neg = len(re.findall(NEGATIVE, title))
    tone = "positive" if pos > neg else "negative" if neg > pos else "neutral"

    age = _hours_old(item.get("published"))
    score = 3.0 if age <= 24 else 2.0 if age <= 72 else 1.0 if age <= 168 else 0.3
    if causal:
        score += 2.0
    if (move > 0 and tone == "positive") or (move < 0 and tone == "negative"):
        score += 2.0
    elif tone != "neutral":
        score -= 1.0
    return {"category": category, "causal": causal, "tone": tone, "score": score, "age": age}


def explain_move(quote: dict, moves: dict, news: list[dict], nifty_pct: float | None) -> str:
    move = quote["changePct"]
    direction = "rose" if move > 0 else "fell" if move < 0 else "was flat"
    lines = [f"**{quote['name']} {direction} {abs(move):.2f}% on {quote['asOf']}"
             + (f", while the Nifty 50 moved {nifty_pct:+.2f}%.**" if nifty_pct is not None else ".**")]

    bullets = []
    # 1. Market-wide vs stock-specific
    if nifty_pct is not None:
        gap = move - nifty_pct
        if abs(move) < SIGNIFICANT_MOVE:
            bullets.append("This is a small move, within the range of normal day-to-day price changes.")
        elif abs(gap) < 0.75 and (move > 0) == (nifty_pct > 0):
            bullets.append("The whole market moved the same way by a similar amount, so this looks mostly "
                           "market-wide rather than company news.")
        else:
            bullets.append(f"It differs from the market by {abs(gap):.2f} percentage points, which suggests "
                           "something specific to the company or its sector.")

    # 2. Volume: heavy trading usually goes with real news
    vr = moves.get("volumeRatio")
    if vr is not None:
        if vr >= 1.5:
            bullets.append(f"Trading volume was {vr:.1f}x its 20-day average, so more traders than usual acted: "
                           "that usually goes with real news.")
        elif vr <= 0.7:
            bullets.append(f"Trading volume was low ({vr:.1f}x its 20-day average), so the move may not mean much.")

    hi, lo = moves.get("high52"), moves.get("low52")
    if hi and lo and quote["price"] >= hi * 0.98:
        bullets.append("The price is near its 52-week high.")
    elif hi and lo and quote["price"] <= lo * 1.02:
        bullets.append("The price is near its 52-week low.")

    # 3. Headlines that could explain it
    analysed = [(i, n, _analyse(n, move)) for i, n in enumerate(news, 1)]
    candidates = sorted((a for a in analysed if a[2]["age"] <= 168 and a[2]["causal"] and a[2]["score"] >= 4.0),
                        key=lambda a: a[2]["score"], reverse=True)
    # One headline per kind of event: the same story is often syndicated under several titles.
    relevant, seen_kinds = [], set()
    for a in candidates:
        if a[2]["category"] not in seen_kinds:
            seen_kinds.add(a[2]["category"])
            relevant.append(a)
        if len(relevant) == 3:
            break
    for idx, item, a in relevant:
        days = round(a["age"] / 24)
        when = "today" if a["age"] <= 24 else "1 day ago" if days <= 1 else f"{days} days ago"
        tone = "" if a["tone"] == "neutral" else f", {a['tone']} tone"
        bullets.append(f"Possibly related ({a['category']}{tone}, {when}): \"{item['title']}\" [{idx}]")

    if not relevant:
        bullets.append("No recent headline clearly matches this move. It may come from sector trends, "
                       "market sentiment or ordinary trading activity.")

    week = moves.get("weekChangePct")
    if week is not None:
        bullets.append(f"Over the last 5 sessions the stock is {week:+.2f}%.")

    lines += [f"- {b}" for b in bullets]
    lines.append("")
    lines.append("This summary is generated by simple keyword rules, not AI: it shows which headlines are "
                 "likely related, not proof of cause. Read the sources to judge for yourself.")
    return "\n".join(lines)
