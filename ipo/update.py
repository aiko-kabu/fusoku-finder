"""毎晩の更新。公開してよい情報は data.json、株価を使った結果は暗号化して private.json に書く。"""
from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import requests

from fusoku.config import ROOT, load_yaml
from fusoku.jquants import JQuants, to_code5

from . import docs_reader, jpx, rules, vault

OUT = ROOT / "docs" / "ipo"
JST = timezone(timedelta(hours=9))
CARRY = ("info", "tries", "error")


def load(p, default):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def dump(p, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")


def key(r):
    return r["code"] + "_" + r["listing_date"]


def merge(rows: list[dict], old: list[dict]) -> list[dict]:
    # 上場日が変更されても引き継げるよう、コードと承認日で突き合わせる
    prev = {(o["code"], o.get("approval_date")): o for o in old}
    for r in rows:
        o = prev.get((r["code"], r.get("approval_date")))
        for k in CARRY:
            if o and o.get(k) is not None:
                r[k] = o[k]
    return rows


def enrich_all(rows, cfg, today):
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("ANTHROPIC_API_KEY が無いので、資料の読み取りは飛ばします")
        return
    have_edinet = bool(os.environ.get("EDINET_API_KEY"))
    lim = (today - timedelta(days=cfg["days_back"])).isoformat()
    usage, n = {}, 0
    for r in rows:
        info = r.get("info")
        done = info and not (have_edinet and info.get("lockup_source") == "nokey")
        if done or r["listing_date"] < lim or r.get("tries", 0) >= cfg["max_attempts"]:
            continue
        if n >= cfg["max_per_run"]:
            break
        n += 1
        try:
            r["info"] = docs_reader.enrich(r, cfg, usage)
            r["tries"], r["error"] = 0, None
            print(f"  {r['code']} {r['name']}: 読み取り完了")
        except Exception as e:  # noqa: BLE001  1社の失敗で全体を止めない
            r["tries"] = r.get("tries", 0) + 1
            r["error"] = "資料を読み取れませんでした"
            msg = str(e)
            for name in ("EDINET_API_KEY", "ANTHROPIC_API_KEY"):
                if os.environ.get(name):
                    msg = msg.replace(os.environ[name], "***")
            print(f"  {r['code']} {r['name']}: 失敗 {type(e).__name__}: {msg[:200]}")
    print(f"資料の読み取り {n}社 / 入力 {usage.get('in', 0):,} 出力 {usage.get('out', 0):,} トークン")


def signal_for(r, jq, cfg, today) -> dict | None:
    c5 = to_code5(r["code"])
    raw = jq.get("/equities/bars/daily", {"code": c5, "from": r["listing_date"], "to": today.isoformat()})
    bars = rules.clean_bars(raw)
    dd = rules.drawdown(bars, cfg["drawdown"]["levels"])
    if not dd:
        return None
    s: dict = {"price": dd, "alerts": [], "split": any((x.get("AdjFactor") or 1) != 1 for x in raw)}
    age = (today - date.fromisoformat(r["listing_date"])).days
    c = cfg["drawdown"]
    if (dd["sessions"] >= c["min_sessions"] and age <= c["max_days"] and r["market"] not in c["exclude_markets"]):
        hit = [x for x in dd["levels"] if dd["close"] <= x["price"]]
        nxt = next((x for x in dd["levels"] if dd["close"] > x["price"]), None)
        if hit:
            s["alerts"].append({"id": f"drop{int(hit[-1]['drop'] * 100)}", "type": "下落",
                                "text": f"高値から{dd['drop']:.0%}安（{hit[-1]['drop']:.0%}水準に到達）"})
        if nxt and dd["close"] <= nxt["price"] * (1 + c["near"]):
            s["alerts"].append({"id": f"near{int(nxt['drop'] * 100)}", "type": "接近",
                                "text": f"{nxt['drop']:.0%}安の{nxt['price']:,.0f}円まであと少し"})

    # 3Q進捗率
    p = cfg["progress"]
    cands = rules.fins_progress(pd.DataFrame(jq.get("/fins/summary", {"code": c5})))
    res = (r.get("info") or {}).get("results")
    if res and res["quarter"] == "3Q" and res["fy_end"]:  # 上場時に公表された短信（jQuantsに無い場合がある）
        pr = rules.progress(res, {k: res["f_" + k] for k in ("op", "ordinary", "net")})
        end = date.fromisoformat(res["fy_end"])
        if pr and not any(x["fy_end"] == res["fy_end"] for x in cands):
            cands.append({"disc": r["listing_date"], "fy_start": (end - timedelta(days=364)).isoformat(),
                          "fy_end": res["fy_end"], "progress": pr})
    for x in cands:
        if not rules.in_listing_year(r["listing_date"], x["fy_start"], x["fy_end"], p["est_disclosure_days"]):
            continue
        end = date.fromisoformat(x["fy_end"])
        s["progress"] = {"min": x["progress"]["min"], "fy_end": x["fy_end"],
                         "est": (end + timedelta(days=p["est_disclosure_days"])).isoformat()}
        opens, closes = end + timedelta(days=p["days_after_fy_end"]), end + timedelta(days=p["est_disclosure_days"])
        if x["progress"]["min"] >= p["min_progress"] and opens <= today <= closes:
            s["alerts"].append({"id": "progress" + x["fy_end"], "type": "進捗",
                                "text": f"3Q進捗率 {x['progress']['min']:.0%}。本決算は{closes.month}/{closes.day}ごろの見込み"})
    return s


def lockup_alerts(r, sig, cfg, today):
    ls = date.fromisoformat(r["listing_date"])
    price = r.get("price")
    for g in (r.get("info") or {}).get("lockups") or []:
        end = date.fromisoformat(g["until"]) if g.get("until") else (
            ls + timedelta(days=g["days"] - 1) if g.get("days") else None)
        if end and 0 <= (end - today).days <= cfg["lockup_notice_days"]:
            sig["alerts"].append({"id": f"lock{end}", "type": "解除", "text": f"{end.month}/{end.day}にロックアップ終了（{g['who'][:20]}）"})
        # 分割があると公開価格と調整後株価を比べられないので、分割の無い銘柄だけ
        if g.get("price_multiple") and price and end and end >= today and not sig.get("split"):
            lv = price * g["price_multiple"]
            if sig["price"]["high"] >= lv:
                sig["alerts"].append({"id": f"x{g['price_multiple']}", "type": "解除",
                                      "text": f"公開価格の{g['price_multiple']:g}倍（{lv:,.0f}円）に到達済み"})
    seen, uniq = set(), []
    for a in sig["alerts"]:
        if a["id"] not in seen:
            seen.add(a["id"])
            uniq.append(a)
    sig["alerts"] = uniq


def notify(new_ipos: int, new_alerts: int, today):
    """公開の場所に出るので、件数だけを書く。銘柄や株価は書かない。"""
    repo, tok = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_TOKEN")
    if not (new_ipos or new_alerts) or not repo or not tok:
        return
    owner, name = repo.split("/")
    parts = [f"新しい上場承認 {new_ipos}件"] * bool(new_ipos) + [f"売買アラート {new_alerts}件"] * bool(new_alerts)
    r = requests.post(f"https://api.github.com/repos/{repo}/issues", timeout=30,
                      headers={"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json"},
                      json={"title": f"IPO {today.month}/{today.day}: " + "、".join(parts),
                            "body": f"@{owner} 中身はこちら → https://{owner}.github.io/{name}/ipo/", "assignees": [owner]})
    print("通知", r.status_code)


def main():
    cfg = load_yaml("ipo.yaml")
    today = datetime.now(JST).date()
    old = load(OUT / "data.json", {"ipos": []})
    rows = merge(jpx.fetch(years=cfg["list"]["years_back"], today=today), old["ipos"])
    known = {(o["code"], o.get("approval_date")) for o in old["ipos"]}
    new_ipos = sum((r["code"], r.get("approval_date")) not in known for r in rows) if known else 0
    enrich_all(rows, cfg["enrich"], today)
    for r in rows:
        r["fig"] = docs_reader.figures(r)
    dump(OUT / "data.json", {"updated": datetime.now(JST).isoformat(timespec="minutes"), "ipos": rows})
    print(f"一覧 {len(rows)}社（新規 {new_ipos}社）")

    new_alerts, pw = 0, os.environ.get("IPO_PASS", "")
    if pw and os.environ.get("JQUANTS_API_KEY"):
        prev = vault.unseal(load(OUT / "private.json", None), pw) if (OUT / "private.json").exists() else None
        sent = (prev or {}).get("sent", {})
        jq, sig = JQuants(), {}
        lim = (today - timedelta(days=cfg["signals"]["track_days"])).isoformat()
        failed = 0
        for r in rows:
            if not lim <= r["listing_date"] <= today.isoformat() or r["technical"]:
                continue
            k = key(r)
            try:
                s = signal_for(r, jq, cfg["signals"], today)
            except Exception as e:  # noqa: BLE001
                failed += 1
                print(f"  {r['code']}: 株価の取得に失敗 {type(e).__name__}")
                if prev and k in prev["signals"]:
                    sig[k] = prev["signals"][k]
                continue
            if not s:
                continue
            lockup_alerts(r, s, cfg["signals"], today)
            for a in s["alerts"]:
                first = sent.setdefault(k, {}).get(a["id"])
                if not first:
                    sent[k][a["id"]] = first = today.isoformat()
                    new_alerts += 1
                a["since"] = first
            sig[k] = s
        if failed and not sig:
            raise RuntimeError("株価をまったく取得できませんでした")
        box = {"updated": datetime.now(JST).isoformat(timespec="minutes"), "signals": sig, "sent": sent}
        dump(OUT / "private.json", vault.seal(box, pw))
        print(f"株価を追跡 {len(sig)}社 / 取得失敗 {failed}社")
    else:
        print("IPO_PASS か JQUANTS_API_KEY が無いので、株価のアラートは飛ばします")
    notify(new_ipos, new_alerts, today)


if __name__ == "__main__":
    main()
