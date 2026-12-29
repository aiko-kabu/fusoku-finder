"""AIに渡す材料（財務・短信PDF・ニュース）を組み立てて、社名を伏せる。"""
from __future__ import annotations

import re
from datetime import date

import pandas as pd

from .config import PDF_DIR
from .jquants import JQuants

# 財務情報から渡す項目（J-Quants V2 /fins/summary の項目名）。無い項目は飛ばす。
FIN_FIELDS = {
    "DiscDate": "開示日",
    "DocType": "書類種別",
    "CurPerType": "期間",
    "CurPerEn": "期末日",
    "Sales": "売上高（期首からの累計）",
    "OP": "営業利益（累計）",
    "OdP": "経常利益（累計）",
    "NP": "純利益（累計）",
    "EPS": "EPS",
    "FSales": "会社予想 売上高",
    "FOP": "会社予想 営業利益",
    "FOdP": "会社予想 経常利益",
    "FNP": "会社予想 純利益",
    "FEPS": "会社予想 EPS",
}


def financials_text(jq: JQuants, code: str, d: date, n: int = 3) -> str:
    fins = jq.fins_summary(code)
    if fins.empty or "DiscDate" not in fins.columns:
        return "（なし）"
    f = fins.copy()
    f["DiscDate"] = pd.to_datetime(f["DiscDate"], errors="coerce")
    f = f[f["DiscDate"] <= pd.Timestamp(d)].sort_values("DiscDate").tail(n)
    if f.empty:
        return "（なし）"
    blocks = []
    for _, row in f.iterrows():
        parts = []
        for k, label in FIN_FIELDS.items():
            if k in row and pd.notna(row[k]) and str(row[k]) != "":
                v = row[k]
                if k == "DiscDate":
                    v = pd.Timestamp(v).date().isoformat()
                parts.append(f"{label}: {v}")
        blocks.append("- " + " / ".join(parts))
    return "\n".join(blocks)


def pdf_text(code: str, d: date, max_chars: int) -> str:
    """data/pdfs/{コード}_{日付}.pdf を手で置いてあれば読む。"""
    cands = list(PDF_DIR.glob(f"{code}_{d:%Y%m%d}*.pdf")) + list(PDF_DIR.glob(f"{code}_{d.isoformat()}*.pdf"))
    if not cands:
        return "（なし）"
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(cands[0]))
        text = "\n".join((p.extract_text() or "") for p in reader.pages[:6])
    except Exception as e:  # noqa: BLE001
        return f"（PDFを読めませんでした: {e}）"
    text = re.sub(r"[ \t]+", " ", text)
    return text[:max_chars]


def mask(text: str, names: list[str], codes: list[str], label: str = "対象企業") -> str:
    """社名・呼び名・銘柄コードを label に置き換える。長い名前から順に。"""
    for n in sorted({x for x in names if x and len(x) >= 2}, key=len, reverse=True):
        text = re.sub(re.escape(n), label, text, flags=re.IGNORECASE)
    for c in codes:
        if c:
            text = re.sub(rf"(?<![0-9A-Za-z]){re.escape(c)}(?![0-9A-Za-z])", "（コード）", text)
    return text


def name_variants(co_name: str, co_name_en: str, aliases: list[str]) -> list[str]:
    out = list(aliases)
    for n in (co_name, co_name_en):
        if not n:
            continue
        out.append(n)
        short = re.sub(r"(株式会社|（株）|\(株\)|ホールディングス|HD|グループ)", "", n).strip()
        if len(short) >= 2:
            out.append(short)
        en_short = re.sub(r"[,.]?\s*(Co\.?,?\s*Ltd\.?|Inc\.?|Corporation|Corp\.?|Holdings|Limited)\s*$", "", n,
                          flags=re.IGNORECASE).strip()
        if len(en_short) >= 3:
            out.append(en_short)
    seen, uniq = set(), []
    for x in out:
        if x and x not in seen:
            seen.add(x)
            uniq.append(x)
    return uniq
