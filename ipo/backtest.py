"""過去のIPOで手法を検証する。集計だけを公開し、個別の売買は暗号化する。"""
from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta

import pandas as pd

from fusoku.config import CACHE_DIR, ROOT, load_yaml
from fusoku.jquants import JQuants, to_code5

from . import jpx, rules, vault
from .update import JST, OUT, dump


def cached(kind: str, name: str, fn) -> pd.DataFrame:
    p = CACHE_DIR / kind / f"{name}.parquet"
    if p.exists():
        return pd.read_parquet(p)
    df = pd.DataFrame(fn())
    if len(df):
        p.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(p)
    return df


def summary(ts: list[dict]) -> dict:
    if not ts:
        return {"n": 0}
    r = pd.Series([t["ret"] for t in ts])
    out = {"n": len(ts), "win": float((r > 0).mean()), "avg": float(r.mean()), "median": float(r.median()),
           "worst": float(r.min()), "excess": float(pd.Series([t["ret"] - t["topix"] for t in ts]).mean())}
    if "ret_plan" in ts[0]:
        out["avg_plan"] = float(pd.Series([t["ret_plan"] for t in ts]).mean())
        out["worst_hold"] = float(pd.Series([t["worst_plan"] for t in ts]).min())
    return out


def main():
    cfg = load_yaml("ipo.yaml")
    c, sg = cfg["backtest"], cfg["signals"]
    today = datetime.now(JST).date()
    rows = [r for r in jpx.fetch(since_year=int(c["from"][:4]), today=today)
            if not r["technical"] and c["from"] <= r["listing_date"] <= today.isoformat()]
    print(f"対象 {len(rows)}社")
    jq = JQuants()
    tpx = jq.topix(date.fromisoformat(c["from"]), today)
    tpx = tpx.assign(C=pd.to_numeric(tpx["C"])).set_index("Date")["C"].sort_index()

    def bench(a, b):
        x, y = tpx[tpx.index <= a], tpx[tpx.index <= b]
        return float(y.iloc[-1] / x.iloc[-1] - 1) if len(x) and len(y) else 0.0

    dd: dict[str, list] = {}
    pg: dict[str, list] = {}
    got = skipped = 0
    variants = [("40・50・60%", [0.4, 0.5, 0.6]), ("50・60%", [0.5, 0.6]), ("60%だけ", [0.6])]
    lab = lambda x: "なし" if x is None else f"-{x:.0%}"  # noqa: E731
    for i, r in enumerate(rows, 1):
        c5 = to_code5(r["code"])
        tag = f"{c5}_{today:%Y%m}"
        try:
            raw = cached("ipo_bars", tag, lambda: jq.get("/equities/bars/daily", {
                "code": c5, "from": r["listing_date"], "to": today.isoformat()}))
            fins = cached("ipo_fins", tag, lambda: jq.get("/fins/summary", {"code": c5}))
        except Exception as e:  # noqa: BLE001
            skipped += 1
            print(f"  {r['code']}: 取得失敗 {type(e).__name__}")
            continue
        b = rules.clean_bars(raw.to_dict("records")) if len(raw) else pd.DataFrame()
        if b.empty:
            skipped += 1
            continue
        got += 1
        base = {"code": r["code"], "name": r["name"], "market": r["market"]}
        if r["market"] not in sg["drawdown"]["exclude_markets"]:
            lim = (date.fromisoformat(r["listing_date"]) + timedelta(days=c["first_level_max_days"])).isoformat()
            for vn, lv in variants:
                for tp in c["take_profit"]:
                    for sl in c["stop_loss"]:
                        t = rules.sim_drawdown(b, lv, tp, sl, c["hold_sessions"], sg["drawdown"]["min_sessions"], lim)
                        if t:
                            dd.setdefault(f"{vn}|+{tp:.0%}|{lab(sl)}", []).append(
                                {**base, **t, "topix": bench(t["entry"], t["exit"])})
        for x in rules.fins_progress(fins):
            if not rules.in_listing_year(r["listing_date"], x["fy_start"], x["fy_end"], sg["progress"]["est_disclosure_days"]):
                continue
            fy = fins[(fins["CurFYEn"] == x["fy_end"]) & (fins["CurPerType"] == "FY")
                      & fins["DocType"].str.contains("FinancialStatements")]
            # 3Qの後に出た業績修正も「発表」とみなす（上方・下方どちらでも売る）
            rev = fins[(fins["CurFYEn"] == x["fy_end"]) & fins["DocType"].str.contains("EarnForecastRevision")]
            start = max((date.fromisoformat(x["fy_end"]) + timedelta(days=sg["progress"]["days_after_fy_end"])).isoformat(),
                        (date.fromisoformat(x["disc"]) + timedelta(days=1)).isoformat())
            ds = [d for d in list(fy["DiscDate"]) + list(rev["DiscDate"]) if d >= start]
            if not len(fy) or not ds:
                continue
            grp = "80%以上" if x["progress"]["min"] >= sg["progress"]["min_progress"] else "80%未満（比較用）"
            for sl in c["stop_loss"]:
                t = rules.sim_progress(b, start, min(ds), sl)
                if t:
                    pg.setdefault(f"{grp}|{lab(sl)}", []).append(
                        {**base, **t, "progress": x["progress"]["min"], "topix": bench(t["entry"], t["exit"])})
        if i % 50 == 0:
            print(f"  {i}/{len(rows)}社")
    if not got:
        raise RuntimeError("株価を1社も取得できませんでした")

    res = {"run": today.isoformat(), "from": c["from"], "companies": got, "skipped": skipped,
           "hold": c["hold_sessions"],
           "drawdown": [dict(zip(("buy", "tp", "sl"), k.split("|")), **summary(v)) for k, v in dd.items()],
           "progress": [dict(zip(("group", "sl"), k.split("|")), **summary(v)) for k, v in pg.items()]}
    main_key = "40・50・60%|+20%|なし"
    res["by_year"] = [{"year": y, **summary([t for t in dd.get(main_key, []) if t["entry"][:4] == y])}
                      for y in sorted({t["entry"][:4] for t in dd.get(main_key, [])})]
    dump(OUT / "backtest.json", res)
    if os.environ.get("IPO_PASS"):
        dump(OUT / "backtest_private.json", vault.seal({"drawdown": dd, "progress": pg}, os.environ["IPO_PASS"]))
    print(json.dumps(res, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
