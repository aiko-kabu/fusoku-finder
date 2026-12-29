"""TDnet（適時開示情報閲覧サービス）から、その日の開示一覧とPDF本文を取る。

TDnet は直近31日分しか残らないので、毎日の運用でだけ使う。
"""
from __future__ import annotations

import html
import io
import json
import re
import time
from datetime import date, timedelta

import requests

from .config import CACHE_DIR

BASE = "https://www.release.tdnet.info/inbs/"
UA = "Mozilla/5.0 (compatible; fusoku-finder/0.2)"
_last = 0.0


def _get(url: str) -> requests.Response | None:
    global _last
    for attempt in range(3):
        wait = 1.0 - (time.time() - _last)
        if wait > 0:
            time.sleep(wait)
        _last = time.time()
        try:
            r = requests.get(url, headers={"User-Agent": UA}, timeout=30)
        except requests.RequestException:
            time.sleep(3 * (attempt + 1))
            continue
        if r.status_code == 404:
            return None
        if r.status_code == 200:
            return r
        time.sleep(3 * (attempt + 1))
    return None


def _cell(row: str, cls: str) -> str:
    m = re.search(rf'<td[^>]*class="[^"]*{cls}[^"]*"[^>]*>(.*?)</td>', row, flags=re.S)
    return m.group(1) if m else ""


def _text(s: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", s)).strip()


def list_day(d: date, refresh: bool = False) -> list[dict]:
    """その日の開示一覧。[{time, code, name, title, pdf}]"""
    path = CACHE_DIR / "tdnet" / f"{d:%Y%m%d}.json"
    if path.exists() and not refresh:
        return json.loads(path.read_text(encoding="utf-8"))
    items: list[dict] = []
    for page in range(1, 40):
        r = _get(f"{BASE}I_list_{page:03d}_{d:%Y%m%d}.html")
        if r is None:
            break
        r.encoding = r.apparent_encoding or "utf-8"
        rows = re.findall(r"<tr[^>]*>(.*?)</tr>", r.text, flags=re.S)
        got = 0
        for row in rows:
            code = _text(_cell(row, "kjCode"))
            title_html = _cell(row, "kjTitle")
            if not code or not title_html:
                continue
            m = re.search(r'href="([^"]+\.pdf)"', title_html)
            items.append({
                "date": d.isoformat(),
                "time": _text(_cell(row, "kjTime")),
                "code": code,
                "name": _text(_cell(row, "kjName")),
                "title": _text(title_html),
                "pdf": (BASE + m.group(1)) if m else "",
            })
            got += 1
        if got == 0:
            break
    path.parent.mkdir(parents=True, exist_ok=True)
    # 当日分は後で増えるので、当日以外だけ確定としてキャッシュする
    if d < date.today():
        path.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    return items


def recent(d: date, days: int) -> list[dict]:
    """d から days 日前までの開示（新しい順）。"""
    out = []
    for i in range(days + 1):
        day = d - timedelta(days=i)
        if day.weekday() >= 5:
            continue
        out += list_day(day, refresh=(i == 0))
    return out


def for_code(items: list[dict], code4: str) -> list[dict]:
    """TDnet のコードは5桁（末尾0）や4桁が混ざるので先頭4文字で比べる。"""
    return [it for it in items if it["code"][:4].upper() == code4.upper()[:4]]


def pdf_text(url: str, max_chars: int) -> str:
    if not url:
        return ""
    key = re.sub(r"[^0-9A-Za-z]", "_", url.split("/")[-1])
    path = CACHE_DIR / "tdnet_pdf" / f"{key}.txt"
    if path.exists():
        return path.read_text(encoding="utf-8")[:max_chars]
    r = _get(url)
    if r is None:
        return ""
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(r.content))
        text = "\n".join((p.extract_text() or "") for p in reader.pages[:8])
    except Exception:  # noqa: BLE001
        return ""
    text = re.sub(r"[ \t\u3000]+", " ", text)
    text = re.sub(r"\n{2,}", "\n", text)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return text[:max_chars]
