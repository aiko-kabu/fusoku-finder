"""テーマ台帳・判定ログ・AI費用の記録。リポジトリの data/ にファイルとして貯める。"""
from __future__ import annotations

import hashlib
import json
from datetime import date

from .config import DATA_DIR

LEDGER = DATA_DIR / "ledger.json"
JUDGE_DIR = DATA_DIR / "judgments"
USAGE = DATA_DIR / "usage.json"
ENGINE = {"不足型", "政策・制度型"}


def _load(path, default):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def _save(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


def item_id(it: dict) -> str:
    key = it.get("pdf") or it.get("link") or (it.get("title", "") + it.get("date", ""))
    return hashlib.sha1(key.encode()).hexdigest()[:12]


class Ledger:
    def __init__(self):
        self.data = _load(LEDGER, {"themes": {}, "stocks": {}})

    # ---- 既存テーマ（AIに渡す） ----
    def themes_text(self, limit: int = 40) -> str:
        ts = sorted(self.data["themes"].values(), key=lambda t: t["last_seen"], reverse=True)[:limit]
        if not ts:
            return "（まだなし）"
        lines = []
        for t in ts:
            last = t["events"][-1]["summary"] if t["events"] else ""
            est = "（推定）" if t.get("first_seen_estimated") else ""
            lines.append(f"- {t['name']}［{t['type']}］初出 {t['first_seen']}{est}、{len(t['events'])}回目まで。直近：{last}")
        return "\n".join(lines)

    # ---- 再判定の要否 ----
    def needs_judgment(self, code: str, items: list[dict], today: date, rejudge_days: int) -> bool:
        st = self.data["stocks"].get(code)
        if not st:
            return True
        last = date.fromisoformat(st["last_judged"])
        if (today - last).days >= rejudge_days:
            return True
        seen = set(st.get("seen", []))
        return any(item_id(it) not in seen for it in items)

    def mark_seen(self, code: str, items: list[dict], today: date, result: dict):
        st = self.data["stocks"].setdefault(code, {"seen": [], "history": []})
        st["last_judged"] = today.isoformat()
        st["seen"] = (st.get("seen", []) + [item_id(it) for it in items])[-300:]
        st["history"] = (st.get("history", []) + [{
            "date": today.isoformat(), "type": result.get("type"), "theme": result.get("theme", ""),
        }])[-50:]

    # ---- テーマの記録 ----
    def add_event(self, result: dict, ev: dict, sources: list[dict], first_seen_estimate=None) -> str | None:
        name = (result.get("theme") or "").strip()
        if not name or result.get("type") in ("理由不明", "エラー", "解析失敗"):
            return None
        tid = hashlib.sha1(name.encode()).hexdigest()[:10]
        th = self.data["themes"].get(tid)
        if th is None:
            est = first_seen_estimate(name) if first_seen_estimate else None
            th = {
                "id": tid, "name": name, "type": result.get("type"),
                "first_seen": est or ev["date"], "first_seen_estimated": bool(est and est < ev["date"]),
                "last_seen": ev["date"], "events": [], "codes": {},
            }
            self.data["themes"][tid] = th
        if result.get("type") in ENGINE:
            th["type"] = result["type"]
        th["last_seen"] = max(th["last_seen"], ev["date"])
        th["codes"][ev["code"]] = ev.get("co_name", "")
        th["events"].append({
            "date": ev["date"], "code": ev["code"], "name": ev.get("co_name", ""),
            "trigger": ev.get("trigger", ""), "type": result.get("type"),
            "freshness": result.get("freshness", ""), "headwind": bool(result.get("headwind")),
            "summary": result.get("reason", ""), "sources": sources[:8],
        })
        return tid

    def save(self):
        _save(LEDGER, self.data)


def log_judgments(rows: list[dict], today: date):
    path = JUDGE_DIR / f"{today:%Y-%m}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")


def month_cost(today: date) -> float:
    return float(_load(USAGE, {}).get(f"{today:%Y-%m}", 0.0))


def add_cost(today: date, jpy: float):
    u = _load(USAGE, {})
    k = f"{today:%Y-%m}"
    u[k] = round(float(u.get(k, 0.0)) + jpy, 1)
    _save(USAGE, u)
