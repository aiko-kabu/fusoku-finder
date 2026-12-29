"""ニュース収集（Google ニュースのRSS検索、日付指定つき）。

急騰日より後に出た記事は渡さない（未来の情報を混ぜない）。
"""
from __future__ import annotations

import hashlib
import html
import json
import re
import time
import urllib.parse
from datetime import date, datetime, timedelta, timezone

import feedparser
import requests

from .config import CACHE_DIR

JST = timezone(timedelta(hours=9))
LOCALES = {
    "ja": "hl=ja&gl=JP&ceid=JP:ja",
    "en": "hl=en-US&gl=US&ceid=US:en",
}
UA = "Mozilla/5.0 (compatible; fusoku-finder/0.1)"
_last = 0.0


def _q(word: str) -> str:
    return f'"{word}"' if " " in word else word


def or_group(words: list[str]) -> str:
    words = [w for w in words if w]
    if not words:
        return ""
    if len(words) == 1:
        return _q(words[0])
    return "(" + " OR ".join(_q(w) for w in words) + ")"


def search(query: str, lang: str, start: date, end: date, limit: int) -> list[dict]:
    """start〜end（両端含む、日本時間）に出た記事。"""
    full = f"{query} after:{(start - timedelta(days=1)).isoformat()} before:{(end + timedelta(days=1)).isoformat()}"
    key = hashlib.sha1(f"{lang}|{full}".encode()).hexdigest()
    path = CACHE_DIR / "news" / f"{key}.json"
    if path.exists():
        items = json.loads(path.read_text(encoding="utf-8"))
    else:
        items = _fetch(full, lang)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    end_dt = datetime(end.year, end.month, end.day, 23, 59, tzinfo=JST)
    start_dt = datetime(start.year, start.month, start.day, tzinfo=JST)
    kept = []
    for it in items:
        if not it.get("published"):
            continue
        pub = datetime.fromisoformat(it["published"])
        if start_dt <= pub <= end_dt:
            kept.append(it)
    kept.sort(key=lambda x: x["published"], reverse=True)
    return kept[:limit]


def _fetch(query: str, lang: str) -> list[dict]:
    global _last
    url = f"https://news.google.com/rss/search?q={urllib.parse.quote(query)}&{LOCALES[lang]}"
    for attempt in range(4):
        wait = 1.5 - (time.time() - _last)
        if wait > 0:
            time.sleep(wait)
        _last = time.time()
        try:
            r = requests.get(url, headers={"User-Agent": UA}, timeout=30)
        except requests.RequestException:
            time.sleep(5 * (attempt + 1))
            continue
        if r.status_code in (429, 503):
            time.sleep(15 * (attempt + 1))
            continue
        if r.status_code != 200:
            return []
        feed = feedparser.parse(r.content)
        items = []
        for e in feed.entries:
            pub = None
            if getattr(e, "published_parsed", None):
                pub = datetime(*e.published_parsed[:6], tzinfo=timezone.utc).astimezone(JST).isoformat()
            src = ""
            if getattr(e, "source", None) is not None:
                src = getattr(e.source, "title", "") or ""
            items.append({
                "title": html.unescape(e.get("title", "")),
                "source": src,
                "published": pub,
                "link": e.get("link", ""),
                "lang": lang,
            })
        return items
    return []


def company_news(names: list[str], d: date, days_before: int, limit: int) -> list[dict]:
    names = [n for n in names if n][:3]
    if not names:
        return []
    start = d - timedelta(days=days_before)
    items = search(or_group(names), "ja", start, d, limit)
    en_names = [n for n in names if re.fullmatch(r"[A-Za-z0-9 .,&\-]+", n)]
    if en_names:
        items += search(or_group(en_names), "en", start, d, max(3, limit // 3))
    return _dedupe(items)[:limit]


def sector_words(sector: str) -> list[str]:
    """東証の業種名から検索用の言葉を作る（例：海運業→海運、非鉄金属→非鉄）。"""
    if not sector:
        return []
    out = [sector]
    short = re.sub(r"(業|製品)$", "", sector)
    if short != sector and len(short) >= 2:
        out.append(short)
    return out


def industry_news(kw_cfg: dict, sector: str, d: date, days_before: int, limit: int) -> list[dict]:
    """仕組みの言葉 × 対象企業の業種名で業界ニュースを探す（英語は仕組みの言葉だけ）。"""
    start = d - timedelta(days=days_before)
    ja_words, en_words = [], []
    for g in kw_cfg.get("groups", {}).values():
        (en_words if g.get("lang") == "en" else ja_words).extend(g.get("words", []))
    terms = sector_words(sector)
    queries = []
    for chunk in _chunks(ja_words, 9):
        queries.append(("ja", chunk, terms))
    for chunk in _chunks(en_words, 8):
        queries.append(("en", chunk, []))
    per_q = max(4, limit // max(1, len(queries)))
    items = []
    for lang, words, terms in queries:
        q = or_group(words)
        if terms:
            q += " " + or_group(terms)
        items += search(q, lang, start, d, per_q)
    return _dedupe(items)[:limit]


def _chunks(xs: list, n: int):
    for i in range(0, len(xs), n):
        yield xs[i:i + n]


def _dedupe(items: list[dict]) -> list[dict]:
    seen, out = set(), []
    for it in items:
        k = re.sub(r"\s+", "", it["title"])[:60]
        if k in seen:
            continue
        seen.add(k)
        out.append(it)
    return out


def format_items(items: list[dict], prefix: str) -> str:
    if not items:
        return "（なし）"
    lines = []
    for i, it in enumerate(items, 1):
        day = (it.get("published") or "")[:10]
        src = f"／{it['source']}" if it.get("source") else ""
        lines.append(f"{prefix}{i}. [{day}{src}] {it['title']}")
    return "\n".join(lines)


def industry_news_ranked(kw_cfg: dict, sector: str, peer_names: list[str], d: date, days_before: int,
                         limit: int) -> list[dict]:
    """業界ニュースを多めに集め、関係の深い順に limit 件に絞る。
    見出しに業種名・同時に上がった同業の社名・仕組みの言葉が入っているほど上位。"""
    items = industry_news(kw_cfg, sector, d, days_before, limit * 4)
    words = []
    for g in kw_cfg.get("groups", {}).values():
        words += [w.strip('"') for w in g.get("words", [])]
    sec = sector_words(sector)
    peers = [p for p in peer_names if p and len(p) >= 2]

    def score(it):
        t = it["title"]
        s = 0
        s += 3 * sum(1 for p in peers if p in t)
        s += 2 * sum(1 for w in sec if w in t)
        s += 1 * sum(1 for w in words if w.lower() in t.lower())
        if it.get("lang") == "en" and not any(w in t for w in sec):
            s -= 1
        return s

    ranked = sorted(items, key=lambda it: (score(it), it.get("published") or ""), reverse=True)
    return [it for it in ranked if score(it) > 0][:limit]
