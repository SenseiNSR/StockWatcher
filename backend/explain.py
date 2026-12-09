"""'Explain this move': pick the best free engine available.

Order:
  1. Ollama - a free AI model running locally on your PC (if Ollama is running)
  2. Claude API - only if credentials are configured (paid, optional)
  3. Built-in rules - always works, free, offline

Every engine explains what happened only. None gives buy/sell/hold calls or price
targets (in India that is regulated advice and needs SEBI registration).
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

from . import rules

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "gemma3:4b")  # fits a 4 GB GPU
CLAUDE_MODEL = "claude-opus-5-5"

SYSTEM_PROMPT = """You explain stock price moves for Indian retail investors in plain, simple English.

You are given a stock's recent daily closing prices, the Nifty 50's move, and a numbered list of recent news headlines.
Write a short explanation of what most likely drove the latest move.

Rules:
- Base the explanation only on the headlines and price data provided. Cite headlines inline as [1], [2] etc.
- If the Nifty 50 moved similarly, say the move looks market-wide.
- Unusually high volume (well above 1x average) means more traders than usual acted, which usually goes with real news;
  low volume suggests a weak signal. Mention it when relevant.
- If no headline plausibly explains the move, say so plainly. Mention broader possibilities (market-wide moves,
  sector trends, normal trading noise) only as possibilities, without inventing specific events.
- Distinguish clearly between what the news says and what is your inference ("likely", "possibly").
- Never recommend buying, selling or holding, never give price targets or predictions, and never say whether
  the stock is a good investment. This is an educational explainer, not investment advice.
- Keep it under 180 words: a one-line summary in bold, then 2-4 short bullet points starting with "- ",
  then one line on what remains uncertain."""


class Unavailable(RuntimeError):
    pass


def build_prompt(quote: dict, moves: dict, news: list[dict], nifty_pct: float | None) -> str:
    closes = "\n".join(f"{d}: {c}" for d, c in moves["closes"])
    headlines = "\n".join(
        f"[{i}] {n['title']} ({n['source']}, {(n['published'] or '')[:10]})"
        for i, n in enumerate(news, 1)
    ) or "(no recent headlines found)"
    week = f"{moves['weekChangePct']}%" if moves["weekChangePct"] is not None else "n/a"
    nifty = f"{nifty_pct:+.2f}%" if nifty_pct is not None else "n/a"
    vol = f"{moves['volumeRatio']}x its 20-day average" if moves.get("volumeRatio") else "n/a"
    return f"""Stock: {quote['name']} ({quote['symbol']})
Latest close: {quote['price']} on {quote['asOf']}, change vs previous close: {quote['change']} ({quote['changePct']}%)
Nifty 50 change the same day: {nifty}
Volume: {vol}
52-week range: {moves.get('low52')} - {moves.get('high52')}
5-session change: {week}

Recent daily closes:
{closes}

Recent headlines:
{headlines}

Explain the latest move."""


def _ollama(prompt: str) -> str:
    body = json.dumps({
        "model": OLLAMA_MODEL,
        "stream": False,
        "options": {"temperature": 0.2},
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
    }).encode()
    req = urllib.request.Request(f"{OLLAMA_URL}/api/chat", data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.loads(resp.read())
    except urllib.error.HTTPError as e:  # e.g. model not pulled yet
        raise Unavailable(f"Ollama error {e.code}: {e.read().decode(errors='ignore')[:200]}") from e
    except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
        raise Unavailable(f"Ollama not reachable at {OLLAMA_URL}") from e
    text = (data.get("message") or {}).get("content", "").strip()
    if not text:
        raise Unavailable("Ollama returned an empty answer")
    return text


def _ollama_running() -> bool:
    try:
        with urllib.request.urlopen(f"{OLLAMA_URL}/api/tags", timeout=1):
            return True
    except Exception:
        return False


def _claude(prompt: str) -> str:
    # Optional paid engine: used only when Claude API credentials exist.
    if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
        raise Unavailable("no Claude credentials")
    import anthropic

    try:
        response = anthropic.Anthropic().beta.messages.create(
            model=CLAUDE_MODEL,
            max_tokens=16000,
            system=SYSTEM_PROMPT,
            output_config={"effort": "medium"},
            betas=["server-side-fallback-2026-07-01"],
            extra_body={"fallbacks": "default"},
            messages=[{"role": "user", "content": prompt}],
        )
    except anthropic.AuthenticationError as e:
        raise Unavailable("Claude credentials are invalid") from e
    if response.stop_reason == "refusal":
        raise Unavailable("Claude declined")
    text = "".join(b.text for b in response.content if b.type == "text").strip()
    if not text:
        raise Unavailable("Claude returned nothing")
    return text


def explain_move(quote: dict, moves: dict, news: list[dict], nifty_pct: float | None) -> tuple[str, str]:
    """Returns (explanation, engine) where engine is 'ollama', 'claude' or 'rules'."""
    prompt = build_prompt(quote, moves, news, nifty_pct)
    if _ollama_running():
        try:
            return _ollama(prompt), "ollama"
        except Unavailable:
            pass
    try:
        return _claude(prompt), "claude"
    except Unavailable:
        pass
    return rules.explain_move(quote, moves, news, nifty_pct), "rules"
