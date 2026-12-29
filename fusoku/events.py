"""急騰日の検出と、その後の株価（答え合わせ）の計算。"""
from __future__ import annotations

import random
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

from .jquants import JQuants, to_code4, to_code5

MARKETS = {"プライム", "スタンダード", "グロース"}


def parse_date(s) -> date:
    if isinstance(s, date):
        return s
    return datetime.strptime(str(s)[:10], "%Y-%m-%d").date()


def add_indicators(df: pd.DataFrame, avg_days: int) -> pd.DataFrame:
    """銘柄ごとに前日比と売買代金の20日平均を付ける。"""
    df = df.copy()
    df["Date"] = pd.to_datetime(df["Date"])
    for col in ("AdjC", "C", "Va"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.sort_values(["Code", "Date"])
    g = df.groupby("Code", sort=False)
    df["ret"] = g["AdjC"].pct_change()
    df["va_avg"] = g["Va"].transform(lambda s: s.rolling(avg_days, min_periods=avg_days // 2).mean().shift(1))
    df["va_ratio"] = df["Va"] / df["va_avg"]
    return df


def limit_up(df: pd.DataFrame) -> pd.Series:
    """ストップ高の日（J-Quants の UL が 1）。"""
    if "UL" not in df.columns:
        return pd.Series(False, index=df.index)
    return df["UL"].astype(str).str.strip().isin(["1", "1.0", "True", "true"])


def surge_mask(df: pd.DataFrame, th: dict) -> pd.Series:
    """急騰の条件。ストップ高に張り付いた日は売買が成立しにくく売買代金が小さくなるので、
    売買代金の条件を免除する。"""
    turnover_ok = (df["Va"] >= th["min_turnover_yen"]) & (df["va_ratio"] >= th["turnover_ratio"])
    return (df["ret"] >= th["min_return"]) & (turnover_ok | limit_up(df))


def shares_outstanding(fins: pd.DataFrame, asof: date) -> float | None:
    """開示日が asof 以前で、期末発行済株式数がある最新の記録から株数を出す。"""
    if fins is None or fins.empty or "DiscDate" not in fins.columns:
        return None
    f = fins.copy()
    f["DiscDate"] = pd.to_datetime(f["DiscDate"], errors="coerce")
    f = f[f["DiscDate"] <= pd.Timestamp(asof)]
    if "ShOutFY" not in f.columns:
        return None
    f["ShOutFY"] = pd.to_numeric(f["ShOutFY"], errors="coerce")
    f = f.dropna(subset=["ShOutFY"]).sort_values("DiscDate")
    if f.empty:
        return None
    row = f.iloc[-1]
    tr = pd.to_numeric(row.get("TrShFY"), errors="coerce") if "TrShFY" in f.columns else np.nan
    return float(row["ShOutFY"] - (0 if pd.isna(tr) else tr))


def market_cap(jq: JQuants, code: str, d: date, close: float) -> float | None:
    sh = shares_outstanding(jq.fins_summary(code), d)
    if sh is None or not close or pd.isna(close):
        return None
    return sh * close


def outcome(prices: pd.Series, topix: pd.Series, d: date, days: int) -> float | None:
    """急騰日の終値から days 営業日後までの、TOPIX比のリターン。"""
    prices = prices.dropna().sort_index()
    topix = topix.dropna().sort_index()
    t0 = pd.Timestamp(d)
    if t0 not in prices.index:
        return None
    after = prices.loc[t0:]
    if len(after) <= days:
        return None
    t1 = after.index[days]
    try:
        tx0 = topix.loc[:t0].iloc[-1]
        tx1 = topix.loc[:t1].iloc[-1]
    except IndexError:
        return None
    return float((after.iloc[days] / after.iloc[0]) / (tx1 / tx0) - 1)


def label(rel: float | None, bt: dict) -> str:
    if rel is None:
        return "未確定"
    if rel >= bt["win_threshold"]:
        return "当たり"
    if rel < bt["lose_threshold"]:
        return "ハズレ"
    return "中間"


def topix_series(jq: JQuants, start: date, end: date) -> pd.Series:
    df = jq.topix(start, end)
    if df.empty:
        return pd.Series(dtype=float)
    df["Date"] = pd.to_datetime(df["Date"])
    return pd.to_numeric(df.set_index("Date")["C"], errors="coerce")


# ---------------- 同じ業種の動き ----------------

def _prev_trading_days(jq: JQuants, d: date, n: int) -> list[pd.DataFrame]:
    """d より前の取引日の日足を新しい順に n 日分。"""
    out, cur, tries = [], d, 0
    while len(out) < n and tries < n + 10:
        cur -= timedelta(days=1)
        tries += 1
        if cur.weekday() >= 5:
            continue
        df = jq.bars_by_date(cur)
        if len(df):
            out.append(df)
    return out


def sector_move(jq: JQuants, d: date, sector: str, master: pd.DataFrame, own_code5: str,
                day_th: float = 0.05, week_th: float = 0.10) -> str:
    """同じ業種で、当日・直近5日にどれだけの銘柄が上がったか。"""
    if not sector or master is None or master.empty or "S33Nm" not in master.columns:
        return "不明"
    peers = master[(master["S33Nm"] == sector) & (master["Code"] != own_code5)]
    if "MktNm" in master.columns:
        peers = peers[peers["MktNm"].isin(MARKETS)]
    if peers.empty:
        return "不明"
    today = jq.bars_by_date(d)
    prev = _prev_trading_days(jq, d, 5)
    if today.empty or len(prev) < 1:
        return "不明"

    def closes(df):
        return pd.to_numeric(df.set_index("Code")["AdjC"], errors="coerce")

    c0 = closes(today)
    c1 = closes(prev[0])
    c5 = closes(prev[-1])
    codes = [c for c in peers["Code"] if c in c0.index]
    names = peers.set_index("Code")["CoName"] if "CoName" in peers.columns else pd.Series(dtype=str)
    day = {c: c0[c] / c1[c] - 1 for c in codes if c in c1.index and c1[c]}
    week = {c: c0[c] / c5[c] - 1 for c in codes if c in c5.index and c5[c]}
    up_day = sorted([c for c, r in day.items() if r >= day_th], key=lambda c: -day[c])
    up_week = [c for c, r in week.items() if r >= week_th]
    ex = "、".join(f"{names.get(c, c)} {day[c]:+.0%}" for c in up_day[:5])
    s = f"{sector}（比較対象 {len(codes)} 社）のうち、当日 +{day_th:.0%} 以上が {len(up_day)} 社"
    if ex:
        s += f"（{ex}）"
    s += f"、直近5営業日で +{week_th:.0%} 以上が {len(up_week)} 社"
    return s


# ---------------- 正解例 ----------------

def positive_events(jq: JQuants, cfg: dict, positives: list[dict], topix: pd.Series, log=print) -> list[dict]:
    th, bt = cfg["surge"], cfg["backtest"]
    out = []
    for p in positives:
        if p.get("date"):
            d0 = d1 = parse_date(p["date"])
        else:
            d0, d1 = parse_date(p["window"][0]), parse_date(p["window"][1])
        df = bars_by_code(jq, p["code"], d0 - timedelta(days=50), min(d1 + timedelta(days=130), date.today()))
        if df.empty:
            log(f"  [注意] {p['name']} の株価が取れませんでした")
            continue
        df = add_indicators(df, th["turnover_avg_days"])
        win = df[(df["Date"] >= pd.Timestamp(d0)) & (df["Date"] <= pd.Timestamp(d1))]
        if win.empty:
            log(f"  [注意] {p['name']} {d0}〜{d1} に取引日がありません")
            continue
        row = win.loc[win["ret"].idxmax()]
        d = row["Date"].date()
        prices = df.set_index("Date")["AdjC"]
        rel = outcome(prices, topix, d, bt["outcome_days"])
        mc = market_cap(jq, p["code"], d, row["C"])
        out.append({
            "kind": "正解例",
            "name": p["name"],
            "code": to_code4(row["Code"]),
            "code5": row["Code"],
            "date": d.isoformat(),
            "ret": float(row["ret"]),
            "turnover": float(row["Va"]),
            "va_ratio": float(row["va_ratio"]) if pd.notna(row["va_ratio"]) else None,
            "market_cap": mc,
            "passes_filter": bool(surge_mask(win.loc[[row.name]], th).iloc[0]) and (mc or 0) >= th["min_market_cap_yen"],
            "limit_up": bool(limit_up(win.loc[[row.name]]).iloc[0]),
            "outcome_rel": rel,
            "outcome": label(rel, bt),
            "aliases": p.get("aliases", []),
            "memo": p.get("memo", ""),
        })
    return out


def bars_by_code(jq: JQuants, code: str, start: date, end: date) -> pd.DataFrame:
    from .config import CACHE_DIR
    code5 = to_code5(code)
    path = CACHE_DIR / "bars_code" / f"{code5}_{start:%Y%m%d}_{end:%Y%m%d}.parquet"
    if path.exists():
        return pd.read_parquet(path)
    rows = jq.get("/equities/bars/daily", {"code": code5, "from": start.isoformat(), "to": end.isoformat()})
    df = pd.DataFrame(rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(path)
    return df


# ---------------- ランダム抽出 ----------------

def random_events(jq: JQuants, cfg: dict, topix: pd.Series, exclude: set[tuple[str, str]],
                  n: int | None = None, log=print) -> list[dict]:
    th, bt = cfg["surge"], cfg["backtest"]
    n = n or bt["random_sample"]
    start, end = parse_date(bt["random_from"]), parse_date(bt["random_to"])
    panel_end = min(end + timedelta(days=130), date.today() - timedelta(days=1))
    log(f"全銘柄の日足を取得：{start - timedelta(days=45)} 〜 {panel_end}（初回は時間がかかります）")
    panel = jq.bars_range(start - timedelta(days=45), panel_end, log=log)
    if panel.empty:
        return []
    panel = add_indicators(panel, th["turnover_avg_days"])

    master = jq.master(end)
    if not master.empty and "MktNm" in master.columns:
        ok_codes = set(master.loc[master["MktNm"].isin(MARKETS), "Code"])
        panel = panel[panel["Code"].isin(ok_codes)]

    cand = panel[surge_mask(panel, th) & (panel["Date"] >= pd.Timestamp(start)) & (panel["Date"] <= pd.Timestamp(end))]
    log(f"条件を満たす急騰日（時価総額チェック前）：{len(cand)} 件")
    idx = list(cand.index)
    random.Random(bt["seed"]).shuffle(idx)

    prices_by_code = {c: g.set_index("Date")["AdjC"] for c, g in panel.groupby("Code")}
    out, seen_codes = [], set()
    for i in idx:
        if len(out) >= n:
            break
        row = cand.loc[i]
        d = row["Date"].date()
        if (to_code4(row["Code"]), d.isoformat()) in exclude or row["Code"] in seen_codes:
            continue
        mc = market_cap(jq, row["Code"], d, row["C"])
        if mc is None or mc < th["min_market_cap_yen"]:
            continue
        seen_codes.add(row["Code"])  # 同じ銘柄ばかりにならないよう1銘柄1件
        rel = outcome(prices_by_code[row["Code"]], topix, d, bt["outcome_days"])
        out.append({
            "kind": "ランダム",
            "name": "",
            "code": to_code4(row["Code"]),
            "code5": row["Code"],
            "date": d.isoformat(),
            "ret": float(row["ret"]),
            "turnover": float(row["Va"]),
            "va_ratio": float(row["va_ratio"]),
            "market_cap": mc,
            "passes_filter": True,
            "limit_up": bool(limit_up(cand.loc[[i]]).iloc[0]),
            "outcome_rel": rel,
            "outcome": label(rel, bt),
            "aliases": [],
            "memo": "",
        })
    log(f"ランダム抽出：{len(out)} 件")
    return out


# ---------------- 毎日の運用：じわ上げ ----------------

def jiwa_flags(panel: pd.DataFrame, topix: pd.Series, cfg: dict) -> pd.DataFrame:
    """じわ上げの条件を満たす日に印を付ける。panel は add_indicators 済みの全銘柄日足。"""
    j = cfg
    df = panel.copy()
    for col in ("AdjH",):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    high_col = "AdjH" if "AdjH" in df.columns else "AdjC"
    g = df.groupby("Code", sort=False)
    df["ret_n"] = g["AdjC"].pct_change(j["days"])
    tx = topix.sort_index()
    tx_ret = tx.pct_change(j["days"])
    df["tx_ret_n"] = df["Date"].map(tx_ret)
    df["rel_n"] = (1 + df["ret_n"]) / (1 + df["tx_ret_n"]) - 1
    df["high_prev"] = g[high_col].transform(lambda s: s.rolling(j["high_days"], min_periods=60).max().shift(1))
    df["new_high"] = df["AdjC"] >= df["high_prev"]
    short = g["Va"].transform(lambda s: s.rolling(j["turnover_short"], min_periods=10).mean())
    long_ = g["Va"].transform(lambda s: s.rolling(j["turnover_long"], min_periods=30).mean().shift(j["turnover_short"]))
    df["va_trend"] = short / long_
    df["jiwa"] = (df["rel_n"] >= j["min_rel_return"]) & df["new_high"] & (df["va_trend"] >= j["turnover_ratio"])
    prev = g["jiwa"].transform(lambda s: s.shift(1).rolling(j["quiet_days"], min_periods=1).max())
    df["jiwa_first"] = df["jiwa"] & (prev.fillna(0) < 1)
    return df


def mcap_from_bars(row) -> float | None:
    """J-Quants V2 の日足には時価総額（百万円）が入っている。"""
    v = pd.to_numeric(row.get("MktCap"), errors="coerce") if hasattr(row, "get") else None
    if v is None or pd.isna(v) or v <= 0:
        return None
    return float(v) * 1e6
