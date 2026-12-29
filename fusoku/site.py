"""GitHub Pages 用のデータを docs/data に書き出す。ページ本体は docs/index.html。"""
from __future__ import annotations

import json
from datetime import date

from .config import ROOT

DOCS = ROOT / "docs"


def _w(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, default=str), encoding="utf-8")


def write_day(d: date, rows: list[dict], ledger: dict, note: str = ""):
    _w(DOCS / "data" / "days" / f"{d.isoformat()}.json", {"date": d.isoformat(), "note": note, "rows": rows})
    idx_path = DOCS / "data" / "days.json"
    days = json.loads(idx_path.read_text(encoding="utf-8")) if idx_path.exists() else []
    summary = {"date": d.isoformat(), "n": len(rows),
               "engine": sum(1 for r in rows if r.get("type") in ("不足型", "政策・制度型"))}
    days = [x for x in days if x["date"] != d.isoformat()] + [summary]
    days.sort(key=lambda x: x["date"], reverse=True)
    _w(idx_path, days)
    _w(DOCS / "data" / "themes.json", list(ledger.get("themes", {}).values()))
