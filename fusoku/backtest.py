"""バックテストの本体。

使い方:
  python -m fusoku.backtest probe              # J-Quants の項目名と取得範囲を確認（無料）
  python -m fusoku.backtest dry-run            # 対象と材料を集め、AI費用の見積もりだけ出す（無料）
  python -m fusoku.backtest run                # AIで判定して結果を出す（有料）
オプション:
  --sample N      ランダム抽出の件数を上書き
  --model NAME    モデル名を上書き
  --positives-only  正解例だけ判定する
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta, timezone

import pandas as pd

from . import config, events, materials, news, report
from .classify import Classifier, build_prompt, estimate_cost_jpy, estimate_tokens
from .jquants import JQuants, save_json

JST = timezone(timedelta(hours=9))


def log(msg: str):
    print(msg, flush=True)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["probe", "dry-run", "run"])
    ap.add_argument("--sample", type=int, default=None)
    ap.add_argument("--model", default=None)
    ap.add_argument("--positives-only", action="store_true")
    args = ap.parse_args(argv)

    run_id = datetime.now(JST).strftime("%Y%m%d-%H%M") + f"-{args.mode}"
    out_dir = config.RESULTS_DIR / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    jq = JQuants()

    if args.mode == "probe":
        res = jq.probe()
        save_json(res, out_dir / "probe.json")
        for k, v in res.items():
            log(f"{k}: {'OK' if v['ok'] else 'NG'} {v.get('rows', '')} {v.get('fields') or v.get('error')}")
        write_latest(out_dir, f"# probe {run_id}\n\n```json\n{json.dumps(res, ensure_ascii=False, indent=2, default=str)}\n```\n")
        return

    cfg = config.thresholds()
    if args.model:
        cfg["ai"]["model"] = args.model
    kw = config.keywords()
    positives = config.testset().get("positives", [])

    # ---- 対象の急騰日を集める ----
    tx = events.topix_series(jq, date(2023, 6, 1), date.today() - timedelta(days=1))
    log("正解例の急騰日を特定")
    evs = events.positive_events(jq, cfg, positives, tx, log=log)
    if not args.positives_only:
        exclude = {(e["code"], e["date"]) for e in evs}
        evs += events.random_events(jq, cfg, tx, exclude, n=args.sample, log=log)

    # ---- 銘柄情報 ----
    master_cache: dict[str, pd.DataFrame] = {}
    for e in evs:
        d = events.parse_date(e["date"])
        key = d.isoformat()
        if key not in master_cache:
            master_cache[key] = jq.master(d)
        m = master_cache[key]
        row = m[m["Code"] == e["code5"]] if not m.empty else m
        if len(row):
            r = row.iloc[0]
            e["co_name"] = r.get("CoName", "")
            e["co_name_en"] = r.get("CoNameEn", "")
            e["sector"] = r.get("S33Nm", "")
        else:
            e.setdefault("co_name", e.get("name", ""))
            e["co_name_en"] = ""
            e["sector"] = ""

    # ---- 材料を集めてプロンプトを作る ----
    ncfg = cfg["news"]
    prompts = []
    for i, e in enumerate(evs, 1):
        d = events.parse_date(e["date"])
        names = materials.name_variants(e.get("co_name", ""), e.get("co_name_en", ""), e.get("aliases", []))
        search_names = [n for n in [e.get("co_name", ""), *(e.get("aliases") or [])[:2]] if n]
        search_names = [materials.name_variants(n, "", [])[-1] for n in search_names]
        cn = news.company_news(list(dict.fromkeys(search_names)), d, ncfg["company_days_before"], ncfg["max_company_items"])
        inds = news.industry_news(kw, e.get("sector", ""), d, ncfg["industry_days_before"],
                                  ncfg["max_industry_items"])
        e["sector_move"] = events.sector_move(jq, d, e.get("sector", ""), master_cache.get(d.isoformat()), e["code5"])
        fields = {
            "sector": e.get("sector") or "不明",
            "event_date": e["date"],
            "ret": f"{e['ret']:+.1%}" + ("（ストップ高）" if e.get("limit_up") else ""),
            "turnover": f"{e['turnover'] / 1e8:.1f}億円",
            "turnover_ratio": f"{e['va_ratio']:.1f}" if e.get("va_ratio") else "不明",
            "sector_move": e["sector_move"],
            "financials": materials.financials_text(jq, e["code5"], d),
            "pdf_text": materials.pdf_text(e["code"], d, ncfg["pdf_max_chars"]),
            "company_news": news.format_items(cn, "N"),
            "industry_news": news.format_items(inds, "I"),
        }
        text = materials.mask(build_prompt(fields), names, [e["code"], e["code5"]])
        e["n_company_news"], e["n_industry_news"] = len(cn), len(inds)
        prompts.append(text)
        if i % 10 == 0:
            log(f"  材料収集 {i}/{len(evs)}")

    est_in = sum(estimate_tokens(p) for p in prompts)
    est_out = 400 * len(prompts)
    est = estimate_cost_jpy(est_in, est_out, cfg["ai"])
    log(f"判定件数 {len(prompts)} 件、入力 約{est_in:,} トークン、AI費用の見積もり 約{est:.0f}円（{cfg['ai']['model']}）")
    (out_dir / "prompt_sample.md").write_text(prompts[0] if prompts else "", encoding="utf-8")
    pd.DataFrame(evs).drop(columns=["aliases"], errors="ignore").to_csv(out_dir / "events.csv", index=False, encoding="utf-8-sig")

    if args.mode == "dry-run":
        md = dry_run_md(run_id, evs, est_in, est, cfg)
        (out_dir / "summary.md").write_text(md, encoding="utf-8")
        write_latest(out_dir, md)
        log(f"J-Quants 呼び出し {jq.calls} 回")
        return

    # ---- AI判定 ----
    clf = Classifier(cfg["ai"])
    rows = []
    with open(out_dir / "judgments.jsonl", "w", encoding="utf-8") as f:
        for i, (e, p) in enumerate(zip(evs, prompts), 1):
            try:
                res = clf.classify(p)
            except Exception as ex:  # noqa: BLE001
                res = {"type": "エラー", "reason": str(ex)[:200]}
            row = {**{k: v for k, v in e.items() if k != "aliases"}, **res, "model": cfg["ai"]["model"]}
            rows.append(row)
            f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
            log(f"  {i}/{len(evs)} {e['code']} {e['date']} → {res.get('type')} {res.get('theme', '')}")

    s = report.summarize(rows)
    meta = {"run_id": run_id, "model": cfg["ai"]["model"], "cost_jpy": clf.cost_jpy()}
    md = report.to_markdown(rows, s, meta)
    (out_dir / "summary.md").write_text(md, encoding="utf-8")
    (out_dir / "report.html").write_text(report.to_html(rows, s, meta), encoding="utf-8")
    pd.DataFrame(rows).to_csv(out_dir / "judgments.csv", index=False, encoding="utf-8-sig")
    write_latest(out_dir, md)
    log(md)


def dry_run_md(run_id, evs, est_in, est, cfg) -> str:
    L = [f"# 見積もり {run_id}", "",
         f"- 判定件数：{len(evs)}（正解例 {sum(e['kind'] == '正解例' for e in evs)}、ランダム {sum(e['kind'] == 'ランダム' for e in evs)}）",
         f"- AI入力 約{est_in:,} トークン、費用の見積もり **約{est:.0f}円**（{cfg['ai']['model']}）", "",
         "| 区分 | 銘柄 | 日付 | 前日比 | 売買代金倍率 | 時価総額 | 条件を満たす | 3ヶ月後(TOPIX比) | 社名ニュース | 業界ニュース |",
         "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for e in evs:
        mc = f"{e['market_cap'] / 1e8:,.0f}億" if e.get("market_cap") else "-"
        L.append(
            f"| {e['kind']} | {e['code']} {e.get('name') or e.get('co_name', '')} | {e['date']} | {e['ret']:+.1%} "
            f"| {e['va_ratio']:.1f}倍 | {mc} | {'○' if e.get('passes_filter') else '×'} "
            f"| {report.fmt_rel(e.get('outcome_rel'))} {e.get('outcome', '')} | {e.get('n_company_news', 0)} | {e.get('n_industry_news', 0)} |"
            if e.get("va_ratio") else
            f"| {e['kind']} | {e['code']} {e.get('name') or e.get('co_name', '')} | {e['date']} | {e['ret']:+.1%} | - | {mc} | × "
            f"| {report.fmt_rel(e.get('outcome_rel'))} {e.get('outcome', '')} | {e.get('n_company_news', 0)} | {e.get('n_industry_news', 0)} |"
        )
    return "\n".join(L) + "\n"


def write_latest(out_dir, md: str):
    (config.RESULTS_DIR / "LATEST.md").write_text(f"最新の結果：`{out_dir.name}`\n\n" + md, encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
