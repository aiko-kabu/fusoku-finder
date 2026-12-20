"""テスト結果のまとめ（Markdown と HTML）。"""
from __future__ import annotations

import html
from collections import Counter

ENGINE = {"不足型", "政策・制度型"}  # 数量×単価の二重エンジン


def summarize(rows: list[dict]) -> dict:
    pos = [r for r in rows if r["kind"] == "正解例"]
    rnd = [r for r in rows if r["kind"] == "ランダム"]
    s = {
        "positives": len(pos),
        "positives_hit": sum(1 for r in pos if r.get("type") in ENGINE),
        "random": len(rnd),
        "random_types": dict(Counter(r.get("type", "") for r in rnd)),
        "by_outcome": {},
    }
    for oc in ("当たり", "中間", "ハズレ", "未確定"):
        grp = [r for r in rnd if r.get("outcome") == oc]
        if grp:
            s["by_outcome"][oc] = {
                "n": len(grp),
                "fusoku": sum(1 for r in grp if r.get("type") in ENGINE),
            }
    fus = [r for r in rnd if r.get("type") in ENGINE and r.get("outcome") in ("当たり", "中間", "ハズレ")]
    s["fusoku_judged"] = len(fus)
    s["fusoku_win"] = sum(1 for r in fus if r["outcome"] == "当たり")
    s["fusoku_lose"] = sum(1 for r in fus if r["outcome"] == "ハズレ")
    known = [r for r in rnd if r.get("outcome") in ("当たり", "中間", "ハズレ")]
    s["base_win"] = sum(1 for r in known if r["outcome"] == "当たり")
    s["base_n"] = len(known)
    return s


def pct(a: int, b: int) -> str:
    return f"{a / b:.0%}" if b else "-"


def fmt_rel(x) -> str:
    return "-" if x is None else f"{x:+.0%}"


def to_markdown(rows: list[dict], s: dict, meta: dict) -> str:
    L = [f"# テスト結果 {meta['run_id']}", ""]
    L.append(f"- モデル：{meta['model']}　／　判定件数：{len(rows)}　／　AI費用の実績：約{meta['cost_jpy']:.0f}円")
    L.append("")
    L.append("## まとめ")
    L.append("")
    L.append(f"- 正解例を二重エンジン（不足型・政策・制度型）と判定：**{s['positives_hit']} / {s['positives']}**")
    if s["fusoku_judged"]:
        L.append(f"- ランダム抽出で二重エンジンと判定したもののうち、3ヶ月後に当たり：**{s['fusoku_win']} / {s['fusoku_judged']}（{pct(s['fusoku_win'], s['fusoku_judged'])}）**、ハズレ：{s['fusoku_lose']}")
    L.append(f"- 参考：ランダム抽出全体の当たり率 {s['base_win']} / {s['base_n']}（{pct(s['base_win'], s['base_n'])}）")
    L.append("")
    L.append("| 3ヶ月後 | 件数 | うち二重エンジン判定 |")
    L.append("| --- | --- | --- |")
    for oc, v in s["by_outcome"].items():
        L.append(f"| {oc} | {v['n']} | {v['fusoku']} |")
    L.append("")
    for kind in ("正解例", "ランダム"):
        L.append(f"## {kind}")
        L.append("")
        L.append("| 銘柄 | 日付 | 前日比 | 判定 | テーマ | 3ヶ月後(TOPIX比) | 理由 |")
        L.append("| --- | --- | --- | --- | --- | --- | --- |")
        for r in rows:
            if r["kind"] != kind:
                continue
            name = r.get("name") or r.get("co_name", "")
            L.append(
                f"| {r['code']} {name} | {r['date']} | {r['ret']:+.1%} | {r.get('type', '')} | {r.get('theme', '')} "
                f"| {fmt_rel(r.get('outcome_rel'))} {r.get('outcome', '')} | {(r.get('reason') or '').replace('|', '／')} |"
            )
        L.append("")
    return "\n".join(L)


def to_html(md_rows: list[dict], s: dict, meta: dict) -> str:
    def cell(x):
        return html.escape(str(x if x is not None else ""))

    trs = []
    for r in md_rows:
        ev = "<br>".join(f"{cell(e.get('source'))}: {cell(e.get('quote'))}" for e in (r.get("evidence") or [])
                         if isinstance(e, dict))
        trs.append(
            "<tr>" + "".join(f"<td>{c}</td>" for c in [
                cell(r["kind"]), cell(f"{r['code']} {r.get('name') or r.get('co_name', '')}"), cell(r["date"]),
                cell(f"{r['ret']:+.1%}"), cell(r.get("type")), cell(r.get("theme")),
                cell(", ".join(r.get("flags") or [])), cell(f"{fmt_rel(r.get('outcome_rel'))} {r.get('outcome', '')}"),
                cell(r.get("reason")), ev,
            ]) + "</tr>"
        )
    head = "".join(f"<th>{h}</th>" for h in
                   ["区分", "銘柄", "日付", "前日比", "判定", "テーマ", "根拠フラグ", "3ヶ月後", "理由", "根拠の引用"])
    return f"""<!doctype html><html lang="ja"><meta charset="utf-8"><title>テスト結果 {meta['run_id']}</title>
<style>body{{font-family:sans-serif;margin:16px}}table{{border-collapse:collapse;font-size:13px}}
td,th{{border:1px solid #ccc;padding:4px 6px;vertical-align:top}}th{{background:#f3f3f3}}</style>
<h1>テスト結果 {meta['run_id']}</h1>
<p>正解例を二重エンジン（不足型・政策・制度型）と判定：<b>{s['positives_hit']} / {s['positives']}</b>
ランダムで二重エンジン判定→当たり：<b>{s['fusoku_win']} / {s['fusoku_judged']}</b>
全体の当たり率：{s['base_win']} / {s['base_n']}　AI費用：約{meta['cost_jpy']:.0f}円</p>
<table><tr>{head}</tr>{''.join(trs)}</table></html>"""
