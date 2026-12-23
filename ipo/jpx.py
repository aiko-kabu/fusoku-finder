"""JPX「新規上場会社情報」の一覧を読む。1社は2行で、上場日と会社名のセルが縦に結合されている。"""
from __future__ import annotations

import re
import time
import unicodedata
from datetime import date
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

BASE = "https://www.jpx.co.jp"
TOP = BASE + "/listing/stocks/new/index.html"
UA = {"User-Agent": "Mozilla/5.0 (personal IPO list tool)"}


def page_url(year: int, this_year: int) -> str:
    n = this_year - year
    return TOP if n == 0 else f"{BASE}/listing/stocks/new/00-archives-{n:02d}.html"


def get(url: str, binary: bool = False):
    for i in range(4):
        try:
            r = requests.get(url, headers=UA, timeout=60)
            if r.status_code == 200:
                time.sleep(1.0)  # サイトに負担をかけない
                if binary:
                    return r.content
                r.encoding = r.apparent_encoding or "utf-8"
                return r.text
            if r.status_code == 404:
                break
        except requests.RequestException:
            pass
        time.sleep(3 * (i + 1))
    raise RuntimeError(f"取得できませんでした: {url}")


def nfkc(s: str) -> str:
    return unicodedata.normalize("NFKC", s or "").strip()


def num(s: str) -> float | None:
    s = nfkc(s).replace(",", "")
    m = re.search(r"\d+(?:\.\d+)?", s)
    return float(m.group(0)) if m else None


def clean_name(s: str) -> str:
    s = re.sub(r"\((?:株|※)\)|株式会社|\*", "", nfkc(s))
    return re.sub(r"\s+", " ", s).strip()


def parse(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    out: list[dict] = []
    for table in soup.find_all("table"):
        if "上場日" not in table.get_text() or "仮条件" not in table.get_text():
            continue
        rows = [tr for tr in table.find_all("tr") if tr.find("td")]
        i = 0
        while i < len(rows):
            a = rows[i].find_all("td", recursive=False)
            dates = re.findall(r"(\d{4})/(\d{1,2})/(\d{1,2})", nfkc(a[0].get_text(" "))) if a else []
            if len(a) < 8 or not dates or i + 1 >= len(rows):
                i += 1
                continue
            b = rows[i + 1].find_all("td", recursive=False)
            i += 2
            if len(b) < 6:
                continue
            b = b[-6:]
            out.append(_row(a, b, dates))
    return out


def _links(td) -> list[str]:
    return [urljoin(BASE, x["href"].strip()) for x in td.find_all("a", href=True)]


def _row(a, b, dates) -> dict:
    iso = ["%04d-%02d-%02d" % tuple(map(int, d)) for d in dates]
    name_link = a[1].find("a", href=True)
    raw_name = name_link.get_text() if name_link else a[1].get_text()
    band = [float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", nfkc(a[5].get_text()))]
    sell = nfkc(b[4].get_text())
    oa = re.search(r"OA\s*([\d,.]+)", sell)
    base_sell = re.sub(r"\(.*?\)", "", sell)
    first = lambda xs: xs[0] if xs else None  # noqa: E731
    k = lambda v: None if v is None else int(round(v * 1000))  # noqa: E731
    return {
        "listing_date": iso[0],
        "approval_date": iso[1] if len(iso) > 1 else None,
        "name": clean_name(raw_name),
        "url": name_link["href"].strip() if name_link else None,
        "code": nfkc(a[2].get_text()).split()[0] if nfkc(a[2].get_text()) else "",
        "market": nfkc(b[0].get_text()).split()[0] if nfkc(b[0].get_text()) else "",
        "band": band[:2] or None,
        "price": num(b[3].get_text()),
        "new_shares": k(num(a[6].get_text())) or 0,
        "sell_shares": k(num(base_sell)) or 0,
        "oa_shares": k(num(oa.group(1))) if oa else 0,
        "technical": "*" in nfkc(a[1].get_text()),
        "docs": {"outline": first(_links(a[3])), "report": first(_links(b[1])), "results": first(_links(b[5]))},
    }


def fetch(years: int | None = None, since_year: int | None = None, today: date | None = None) -> list[dict]:
    today = today or date.today()
    first = since_year if since_year else today.year - (years or 1) + 1
    rows: dict[str, dict] = {}
    for y in range(today.year, first - 1, -1):
        got = parse(get(page_url(y, today.year)))
        # 年明け直後はバックナンバーの切り替わりがずれることがあるので、年ではなく重複で整理する
        if not got and y != today.year:
            raise RuntimeError(f"{y}年の一覧を読み取れませんでした（ページの形が変わった可能性）")
        for r in got:
            rows.setdefault(r["code"] + r["listing_date"], r)
    if not rows:
        raise RuntimeError("一覧が空です（ページの形が変わった可能性）")
    return sorted(rows.values(), key=lambda r: (r["listing_date"], r["code"]), reverse=True)
