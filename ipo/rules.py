"""売買条件の計算。アラートと検証の両方が同じ関数を使う。"""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd


def clean_bars(rows: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df = df.rename(columns={"AdjO": "o", "AdjH": "h", "AdjL": "l", "AdjC": "c"})[["Date", "o", "h", "l", "c"]]
    for k in "ohlc":
        df[k] = pd.to_numeric(df[k], errors="coerce")
    df = df.dropna()  # 値がつかなかった日を除く
    return df[df["c"] > 0].sort_values("Date").reset_index(drop=True)


def drawdown(bars: pd.DataFrame, levels: list[float]) -> dict | None:
    if bars.empty:
        return None
    i = int(bars["h"].idxmax())
    high, close = float(bars["h"][i]), float(bars["c"].iloc[-1])
    return {"high": high, "high_date": bars["Date"][i], "close": close, "date": bars["Date"].iloc[-1],
            "first": float(bars["o"].iloc[0]), "drop": 1 - close / high, "sessions": len(bars),
            "levels": [{"drop": lv, "price": round(high * (1 - lv), 1)} for lv in levels]}


def _n(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def progress(actual: dict, forecast: dict) -> dict | None:
    """営業・経常・純利益の進捗率。取れた項目だけを使い、2項目以上かつ予想が黒字のときだけ返す。"""
    p = {}
    for k in ("op", "ordinary", "net"):
        a, f = _n(actual.get(k)), _n(forecast.get(k))
        if a is None or f is None:
            continue
        if f <= 0:
            return None
        p[k] = a / f
    return {**p, "min": min(p.values())} if len(p) >= 2 else None


def fins_progress(fins: pd.DataFrame) -> list[dict]:
    """各年度の3Q発表ごとに、その時点で出ていた通期予想との進捗率を返す。"""
    out = []
    if fins.empty:
        return out
    fins = fins.sort_values(["DiscDate", "DiscTime"])
    q3 = fins[(fins["CurPerType"] == "3Q") & fins["DocType"].str.contains("FinancialStatements")]
    for _, r in q3.iterrows():
        for pre in ("", "NC"):
            act = {"op": r.get(pre + "OP"), "ordinary": r.get(pre + "OdP"), "net": r.get(pre + "NP")}
            fc = {"op": r.get("F" + pre + "OP"), "ordinary": r.get("F" + pre + "OdP"), "net": r.get("F" + pre + "NP")}
            p = progress(act, fc)
            if p:
                break
        if p:
            out.append({"disc": r["DiscDate"], "fy_start": r["CurFYSt"], "fy_end": r["CurFYEn"], "progress": p})
    return out


def in_listing_year(listing: str, fy_start: str, fy_end: str, est_days: int) -> bool:
    """上場した年度の決算だけを対象にする（翌期は除く）。期末後〜本決算前の上場は含める。"""
    ls = date.fromisoformat(listing)
    return date.fromisoformat(fy_start) <= ls <= date.fromisoformat(fy_end) + timedelta(days=est_days)


def sim_drawdown(b: pd.DataFrame, levels, tp: float, sl: float | None, hold: int,
                 min_sessions: int, max_day: str) -> dict | None:
    """下落の分割買い。前日までの高値で指値を決め、1回あたり予定額の等分を買う。

    同じ日に利確と損切りの両方に届いた場合は損切りとし、買った当日の利確は数えない。
    """
    n = len(levels)
    high = float(b["h"].iloc[:min_sessions].max()) if len(b) > min_sessions else None
    if high is None:
        return None
    fills: list[float] = []
    start = None
    for i in range(min_sessions, len(b)):
        o, h, l, c, d = b.loc[i, ["o", "h", "l", "c", "Date"]]
        if start is None and d > max_day:
            return None
        had = len(fills)
        if had:
            shares = sum(1 / p for p in fills)          # 1回分の資金を1とする
            avg = had / shares
            if sl is not None:
                stop = (had - sl * n) / shares          # 損失が予定額×slになる価格
                if stop > 0 and l <= stop:
                    return _done(fills, min(o, stop), start, i, n, "損切り", b)
            if h >= avg * (1 + tp):
                return _done(fills, max(o, avg * (1 + tp)), start, i, n, "利確", b)
        if had < n:
            for lv in levels[had:]:
                limit = high * (1 - lv)
                if l > limit:
                    break
                fills.append(min(o, limit))
                if start is None:
                    start = i
            if len(fills) > had and sl is not None:
                shares = sum(1 / p for p in fills)
                stop = (len(fills) - sl * n) / shares
                if stop > 0 and l <= stop:
                    return _done(fills, min(stop, min(fills)), start, i, n, "損切り", b)
        if start is None:
            high = max(high, h)
        elif i - start >= hold:
            return _done(fills, c, start, i, n, "期限", b)
    return None  # 決着前（期間不足）は集計に入れない


def _done(fills, px, start, i, n, why, b) -> dict:
    pnl = sum(px / p - 1 for p in fills)
    seg = b["l"].iloc[start:i + 1].min()
    worst = min(0.0, sum(max(seg, 0) / p - 1 for p in fills) / n)
    return {"entry": b["Date"][start], "exit": b["Date"][i], "fills": len(fills), "why": why,
            "ret": pnl / len(fills), "ret_plan": pnl / n, "worst_plan": worst}


def sim_progress(b: pd.DataFrame, entry_from: str, disc: str, sl: float | None) -> dict | None:
    """entry_from 以降の最初の寄りで買い、発表日の翌営業日の寄りで売る。"""
    e = b[b["Date"] >= entry_from]
    x = b[b["Date"] > disc]
    if e.empty or x.empty or e.index[0] >= x.index[0]:
        return None
    i0, i1 = int(e.index[0]), int(x.index[0])
    px = float(b["o"][i0])
    for i in range(i0, i1):
        if sl is not None and b["l"][i] <= px * (1 - sl):
            out = px * (1 - sl) if i == i0 else min(float(b["o"][i]), px * (1 - sl))
            return {"entry": b["Date"][i0], "exit": b["Date"][i], "why": "損切り", "ret": out / px - 1}
    return {"entry": b["Date"][i0], "exit": b["Date"][i1], "why": "発表後", "ret": float(b["o"][i1]) / px - 1}
