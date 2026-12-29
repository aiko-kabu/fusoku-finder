"""毎晩の処理。

  python -m fusoku.daily                 # 今日の分を判定してメールとページを更新
  python -m fusoku.daily --date 2026-12-26
  python -m fusoku.daily --dry-run       # AIを使わず、対象と材料だけ確認（無料）
  python -m fusoku.daily --no-mail       # メールを送らない
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

import pandas as pd

from . import config, events, materials, news, site, tdnet
from .classify import BatchClassifier, estimate_cost_jpy, estimate_tokens
from .jquants import JQuants, to_code4
from .ledger import ENGINE, Ledger, add_cost, log_judgments, month_cost
from .mailer import send_report

JST = timezone(timedelta(hours=9))
LABELS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


import time as _time
_T0 = _time.time()


def log(msg: str):
    print(f"[{_time.time() - _T0:6.0f}s] {msg}", flush=True)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=None)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-mail", action="store_true")
    args = ap.parse_args(argv)

    d = events.parse_date(args.date) if args.date else datetime.now(JST).date()
    cfg = config.thresholds()
    dc, th = cfg["daily"], cfg["surge"]
    jq = JQuants()
    led = Ledger()

    # ---- 1. 株価 ----
    today_bars = fresh_bars(jq, d)
    if today_bars.empty:
        log(f"{d} の株価データがありません（休場日か、まだ更新されていません）")
        if not args.no_mail and not args.dry_run and d.weekday() < 5:
            send_report(d, [], {}, note="本日の株価データがありませんでした（休場日か、データ更新前の可能性があります）。")
        return

    log("日足を読み込み（初回は約1年分を取得するので時間がかかります）")
    panel = jq.bars_range(d - timedelta(days=430), d, log=log)
    panel = events.add_indicators(panel, th["turnover_avg_days"])
    tx = events.topix_series(jq, d - timedelta(days=430), d)
    panel = events.jiwa_flags(panel, tx, cfg["jiwa"])
    master = jq.master(d)
    mrow = master.set_index("Code") if not master.empty else pd.DataFrame()

    today = panel[panel["Date"] == pd.Timestamp(d)].copy()
    log(f"当日の銘柄 {len(today)}、+{th['min_return']:.0%}以上 {int((today['ret'] >= th['min_return']).sum())}、"
        f"急騰条件（時価総額・市場の前） {int(events.surge_mask(today, th).sum())}")
    if "MktNm" in master.columns:
        mk = master["MktNm"].value_counts().head(6).to_dict()
        today = today[today["Code"].isin(set(master.loc[master["MktNm"].isin(events.MARKETS), "Code"]))]
        log(f"市場で絞った後 {len(today)}（銘柄一覧の市場：{mk}）")
    # 時価総額は条件を満たした候補だけ調べる（当日分は日足の時価総額が空のことがあるので、空なら財務情報から計算）
    cand = today[events.surge_mask(today, th) | today["jiwa_first"].fillna(False)].copy()
    cand["mcap"] = cand.apply(events.mcap_from_bars, axis=1)
    miss = cand["mcap"].isna()
    if miss.any():
        log(f"日足に時価総額がない候補 {int(miss.sum())} 件は財務情報から計算")
        cand.loc[miss, "mcap"] = [events.market_cap(jq, c, d, cl) for c, cl in zip(cand.loc[miss, "Code"], cand.loc[miss, "C"])]
    small = cand[cand["mcap"].fillna(0) < th["min_market_cap_yen"]]
    if len(small):
        log(f"時価総額100億円未満で除外 {len(small)} 件")
    today = cand[cand["mcap"].fillna(0) >= th["min_market_cap_yen"]]
    surge = today[events.surge_mask(today, th)]
    jiwa = today[today["jiwa_first"] & ~today.index.isin(surge.index)]
    log(f"急騰 {len(surge)} 件、じわ上げ（初回） {len(jiwa)} 件")

    evs = []
    for kind, df in (("急騰", surge), ("じわ上げ", jiwa)):
        for _, r in df.iterrows():
            code5 = r["Code"]
            info = mrow.loc[code5] if code5 in mrow.index else {}
            trig = "ストップ高" if (kind == "急騰" and events.limit_up(df.loc[[r.name]]).iloc[0]) else kind
            evs.append({
                "date": d.isoformat(), "code": to_code4(code5), "code5": code5,
                "co_name": info.get("CoName", "") if len(info) else "",
                "co_name_en": info.get("CoNameEn", "") if len(info) else "",
                "sector": info.get("S33Nm", "") if len(info) else "",
                "trigger": trig, "ret": float(r["ret"]), "turnover": float(r["Va"]),
                "va_ratio": float(r["va_ratio"]) if pd.notna(r["va_ratio"]) else None,
                "rel_20d": float(r["rel_n"]) if pd.notna(r.get("rel_n")) else None,
                "mcap": float(r["mcap"]),
            })
    evs.sort(key=lambda e: e["ret"], reverse=True)
    if len(evs) > dc["max_events"]:
        log(f"対象が多いので上位 {dc['max_events']} 件に絞ります（全 {len(evs)} 件）")
        evs = evs[:dc["max_events"]]

    # ---- 2. 材料 ----
    disclosures = tdnet.recent(d, dc["tdnet_days"])
    log(f"TDnet 開示 {len(disclosures)} 件（直近 {dc['tdnet_days']} 日）")
    surged_names = defaultdict(list)
    for e in evs:
        surged_names[e["sector"]].append(e["co_name"])
    kw = config.keywords()
    ind_cache: dict[str, list] = {}
    for e in evs:
        e["names"] = materials.name_variants(e["co_name"], e["co_name_en"], [])
        e["disclosures"] = tdnet.for_code(disclosures, e["code"])
        short = e["names"][-1] if e["names"] else e["co_name"]
        e["news"] = news.company_news([e["co_name"], short], d, cfg["news"]["company_days_before"],
                                      cfg["news"]["max_company_items"])
        e["sector_move"] = events.sector_move(jq, d, e["sector"], master, e["code5"])
        if e["sector"] not in ind_cache:
            peers = [n for n in surged_names[e["sector"]]]
            ind_cache[e["sector"]] = news.industry_news_ranked(kw, e["sector"], peers, d,
                                                               cfg["news"]["industry_days_before"],
                                                               dc["industry_items"])
        items = e["disclosures"] + e["news"]
        if not items:
            e["status"] = "材料なし"
        elif not led.needs_judgment(e["code"], items, d, dc["rejudge_days"]):
            e["status"] = "前回判定を継続"
        else:
            e["status"] = "判定"
            e["pdf_texts"] = read_pdfs(e["disclosures"], dc)
            e["financials"] = materials.financials_text(jq, e["code5"], d)

    targets = [e for e in evs if e["status"] == "判定"]
    log(f"AI判定 {len(targets)} 件、材料なし {sum(e['status'] == '材料なし' for e in evs)} 件、"
        f"前回判定を継続 {sum(e['status'] == '前回判定を継続' for e in evs)} 件")

    # ---- 3. AI判定（同じ業種はまとめて） ----
    system_text = config.prompt("daily_system.md")
    groups = defaultdict(list)
    for e in targets:
        groups[e["sector"]].append(e)
    clf = None if args.dry_run else BatchClassifier(cfg["ai"])
    budget, spent0 = dc["monthly_budget_jpy"], month_cost(d)
    note = ""
    for sector, grp in groups.items():
        for i in range(0, len(grp), 5):
            chunk = grp[i:i + 5]
            user_text = build_group_prompt(chunk, ind_cache.get(sector, []), led.themes_text())
            est = estimate_cost_jpy(estimate_tokens(user_text) + estimate_tokens(system_text), 500 * len(chunk), cfg["ai"])
            if args.dry_run:
                for e in chunk:
                    e["result"] = {"type": "（dry-run）"}
                continue
            if spent0 + clf.cost_jpy() + est > budget:
                note = f"今月のAI費用が上限（{budget}円）に達したため、一部の判定を止めました。"
                for e in chunk:
                    e["status"] = "予算超過で未判定"
                continue
            try:
                res = clf.classify_group(system_text, user_text)
            except Exception as ex:  # noqa: BLE001
                log(f"  AIエラー: {ex}")
                res = []
            by_label = {r.get("label"): r for r in res}
            for j, e in enumerate(chunk):
                e["result"] = by_label.get(LABELS[j], {"type": "エラー", "reason": "AIの出力を読めませんでした"})
            log(f"  {sector}: {len(chunk)} 社判定")

    # ---- 4. 記録 ----
    for e in evs:
        if e["status"] == "前回判定を継続":
            h = led.data["stocks"].get(e["code"], {}).get("history", [])
            e["result"] = {"type": h[-1]["type"] if h else "", "theme": h[-1]["theme"] if h else "",
                           "reason": "新しい材料がないため前回の判定を継続"}
        if e["status"] != "判定" or args.dry_run:
            continue
        r = e.get("result", {})
        srcs = [{"title": x["title"], "url": x.get("pdf", ""), "date": x["date"], "kind": "開示"} for x in e["disclosures"]]
        srcs += [{"title": x["title"], "url": x.get("link", ""), "date": (x.get("published") or "")[:10], "kind": "ニュース"}
                 for x in e["news"]]
        e["theme_id"] = led.add_event(r, e, srcs, first_seen_estimate=lambda name: estimate_first_seen(name, d))
        led.mark_seen(e["code"], e["disclosures"] + e["news"], d, r)

    rows = [public_row(e) for e in evs]
    if not args.dry_run:
        cost = clf.cost_jpy() if clf else 0.0
        add_cost(d, cost)
        log_judgments(rows, d)
        led.save()
        log(f"AI費用 約{cost:.0f}円（今月 約{month_cost(d):.0f}円）")
    site.write_day(d, rows, led.data, note)
    if not args.no_mail and not args.dry_run:
        send_report(d, rows, led.data, note=note)
    log("完了")


def fresh_bars(jq: JQuants, d: date) -> pd.DataFrame:
    path = config.CACHE_DIR / "bars" / f"{d:%Y%m%d}.parquet"
    if path.exists() and len(pd.read_parquet(path)) == 0:
        path.unlink()
    return jq.bars_by_date(d)


def read_pdfs(discs: list[dict], dc: dict) -> list[tuple[str, str]]:
    out = []
    for x in discs:
        if len(out) >= dc["max_pdfs"]:
            break
        t = x["title"]
        if any(w in t for w in dc["skip_title_words"]) or not any(w in t for w in dc["pdf_title_words"]):
            continue
        text = tdnet.pdf_text(x["pdf"], dc["pdf_chars"])
        if text:
            out.append((t, text))
    return out


def build_group_prompt(chunk: list[dict], industry: list[dict], themes: str) -> str:
    parts = ["## 既存のテーマ一覧", themes, "", "## 業界ニュース（I）", news.format_items(industry, "I"), ""]
    for j, e in enumerate(chunk):
        lb = LABELS[j]
        rel = f"、20日のTOPIX比 {e['rel_20d']:+.0%}" if e.get("rel_20d") is not None else ""
        va = f"、売買代金は20日平均の {e['va_ratio']:.1f} 倍" if e.get("va_ratio") else ""
        disc_list = "\n".join(f"{lb}-D{i}. [{x['date']} {x['time']}] {x['title']}" for i, x in enumerate(e["disclosures"], 1)) or "（なし）"
        pdfs = "\n\n".join(f"〈{t}〉\n{txt}" for t, txt in e.get("pdf_texts", [])) or "（なし）"
        block = "\n".join([
            f"## 対象企業{lb}",
            f"- 業種：{e['sector'] or '不明'}",
            f"- きっかけ：{e['trigger']}（前日比 {e['ret']:+.1%}{va}{rel}）",
            f"- 同じ業種の動き：{e['sector_move']}",
            "", f"### 財務情報（{lb}-F）", e.get("financials", "（なし）"),
            "", f"### 直近の適時開示（{lb}-D）", disc_list,
            "", f"### 開示の本文（抜粋）", pdfs,
            "", f"### 社名ニュース（{lb}-N）", news.format_items(e["news"], f"{lb}-N"), "",
        ])
        parts.append(block)
    text = "\n".join(parts)
    # 自社の欄だけでなく、他社の欄や業界ニュースに出てくる社名も伏せる
    for j, e in enumerate(chunk):
        text = materials.mask(text, e["names"], [e["code"], e["code5"]], label=f"対象企業{LABELS[j]}")
    return text


def estimate_first_seen(name: str, d: date) -> str | None:
    """新しいテーマの初出日を、過去1年のニュースからざっくり推定する。"""
    try:
        items = news.search(name, "ja", d - timedelta(days=365), d, 100)
    except Exception:  # noqa: BLE001
        return None
    days = sorted((it.get("published") or "")[:10] for it in items if it.get("published"))
    return days[0] if days else None


def public_row(e: dict) -> dict:
    r = e.get("result", {}) or {}
    return {
        "date": e["date"], "code": e["code"], "name": e["co_name"], "sector": e["sector"],
        "trigger": e["trigger"], "ret": e["ret"], "va_ratio": e.get("va_ratio"), "rel_20d": e.get("rel_20d"),
        "mcap": e["mcap"], "status": e["status"],
        "type": r.get("type", ""), "theme": r.get("theme", ""), "freshness": r.get("freshness", ""),
        "headwind": bool(r.get("headwind")), "flags": r.get("flags", []), "reason": r.get("reason", ""),
        "evidence": r.get("evidence", []), "confidence": r.get("confidence"),
        "theme_id": e.get("theme_id"), "sector_move": e.get("sector_move", ""),
        "disclosures": [{"title": x["title"], "url": x["pdf"], "date": x["date"]} for x in e.get("disclosures", [])][:8],
        "news": [{"title": x["title"], "url": x.get("link", ""), "date": (x.get("published") or "")[:10]}
                 for x in e.get("news", [])][:8],
    }


if __name__ == "__main__":
    sys.exit(main())
