"""J-Quants API V2 クライアント（APIキー方式）。

取得したデータは data/cache に保存し、2回目以降はAPIを呼ばない。
"""
from __future__ import annotations

import json
import os
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import requests

from .config import CACHE_DIR

BASE = "https://api.jquants.com/v2"
MIN_INTERVAL = 1.1  # Lightプランは60回/分


def to_code5(code: str) -> str:
    code = str(code).strip()
    return code if len(code) == 5 else code + "0"


def to_code4(code: str) -> str:
    code = str(code).strip()
    return code[:4] if len(code) == 5 and code.endswith("0") else code


class JQuants:
    def __init__(self, api_key: str | None = None):
        self.api_key = api_key or os.environ.get("JQUANTS_API_KEY", "")
        if not self.api_key:
            raise RuntimeError("JQUANTS_API_KEY が設定されていません")
        self.session = requests.Session()
        self.session.headers["x-api-key"] = self.api_key
        self._last = 0.0
        self.calls = 0

    # ---- 低レベル ----
    def get(self, path: str, params: dict) -> list[dict]:
        rows: list[dict] = []
        params = dict(params)
        while True:
            data = self._request(path, params)
            rows.extend(data.get("data", []))
            key = data.get("pagination_key")
            if not key:
                return rows
            params["pagination_key"] = key

    def _request(self, path: str, params: dict) -> dict:
        for attempt in range(6):
            wait = MIN_INTERVAL - (time.time() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.time()
            self.calls += 1
            r = self.session.get(BASE + path, params=params, timeout=60)
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(5 * (attempt + 1))
                continue
            if r.status_code != 200:
                raise RuntimeError(f"J-Quants {path} {params} -> {r.status_code}: {r.text[:300]}")
            return r.json()
        raise RuntimeError(f"J-Quants {path} {params}: リトライ上限")

    # ---- 株価 ----
    def bars_by_date(self, d: date) -> pd.DataFrame:
        """全銘柄のその日の日足。休業日は空。"""
        path = CACHE_DIR / "bars" / f"{d:%Y%m%d}.parquet"
        if path.exists():
            return pd.read_parquet(path)
        rows = self.get("/equities/bars/daily", {"date": d.strftime("%Y-%m-%d")})
        df = pd.DataFrame(rows)
        path.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(path)
        return df

    def bars_range(self, start: date, end: date, log=print) -> pd.DataFrame:
        frames = []
        d = start
        n = 0
        while d <= end:
            if d.weekday() < 5:
                df = self.bars_by_date(d)
                if len(df):
                    frames.append(df)
                n += 1
                if n % 50 == 0:
                    log(f"  日足 {d} まで取得（API呼び出し {self.calls} 回）")
            d += timedelta(days=1)
        if not frames:
            return pd.DataFrame()
        return pd.concat(frames, ignore_index=True)

    # ---- 財務 ----
    def fins_summary(self, code: str) -> pd.DataFrame:
        code5 = to_code5(code)
        path = CACHE_DIR / "fins" / f"{code5}.parquet"
        if path.exists() and _fresh(path, days=7):
            return pd.read_parquet(path)
        rows = self.get("/fins/summary", {"code": code5})
        df = pd.DataFrame(rows)
        path.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(path)
        return df

    # ---- 銘柄一覧 ----
    def master(self, d: date) -> pd.DataFrame:
        path = CACHE_DIR / "master" / f"{d:%Y%m%d}.parquet"
        if path.exists():
            return pd.read_parquet(path)
        rows = self.get("/equities/master", {"date": d.strftime("%Y-%m-%d")})
        df = pd.DataFrame(rows)
        path.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(path)
        return df

    # ---- TOPIX ----
    def topix(self, start: date, end: date) -> pd.DataFrame:
        path = CACHE_DIR / "topix" / f"{start:%Y%m%d}_{end:%Y%m%d}.parquet"
        if path.exists():
            return pd.read_parquet(path)
        rows = self.get(
            "/indices/bars/daily/topix",
            {"from": start.strftime("%Y-%m-%d"), "to": end.strftime("%Y-%m-%d")},
        )
        df = pd.DataFrame(rows)
        path.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(path)
        return df

    # ---- 調査用 ----
    def probe(self, sample_code: str = "86970", sample_date: str = "2025-10-24") -> dict:
        out = {}
        tests = {
            "bars_daily": ("/equities/bars/daily", {"code": sample_code, "date": sample_date}),
            "master": ("/equities/master", {"code": sample_code}),
            "fins_summary": ("/fins/summary", {"code": sample_code}),
            "topix": ("/indices/bars/daily/topix", {"from": sample_date, "to": sample_date}),
            "bars_old": ("/equities/bars/daily", {"code": sample_code, "date": "2021-01-05"}),
        }
        for name, (path, params) in tests.items():
            try:
                data = self._request(path, params)
                rows = data.get("data", [])
                out[name] = {"ok": True, "rows": len(rows), "fields": list(rows[-1].keys()) if rows else [],
                             "sample": rows[-1] if rows else None}
            except Exception as e:  # noqa: BLE001
                out[name] = {"ok": False, "error": str(e)[:400]}
        return out


def _fresh(path: Path, days: int) -> bool:
    age = datetime.now().timestamp() - path.stat().st_mtime
    return age < days * 86400


def save_json(obj, path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
