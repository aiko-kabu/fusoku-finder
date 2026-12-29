"""22時のメール（スマホで読む要約）。Gmail のアプリパスワードで送る。

必要な Secrets: MAIL_USER（送信元のGmail）、MAIL_APP_PASSWORD、MAIL_TO（送り先）
"""
from __future__ import annotations

import html
import os
import smtplib
from collections import defaultdict
from datetime import date
from email.mime.text import MIMEText

from .ledger import ENGINE

SITE_URL = os.environ.get("SITE_URL", "https://aiko-kabu.github.io/fusoku-finder/")


def esc(x) -> str:
    return html.escape(str(x if x is not None else ""))


def kabutan(code: str) -> str:
    return f"https://kabutan.jp/stock/?code={code}"


def build_html(d: date, rows: list[dict], ledger: dict, note: str = "") -> tuple[str, str]:
    engine = [r for r in rows if r.get("type") in ENGINE]
    heads = [r for r in rows if r.get("headwind")]
    themes = defaultdict(list)
    for r in engine:
        themes[r.get("theme") or "（テーマ名なし）"].append(r)
    others = defaultdict(int)
    for r in rows:
        if r.get("type") not in ENGINE:
            others[r.get("type") or r.get("status")] += 1

    subj = f"二重エンジン {d:%m/%d}：{len(engine)}銘柄・{len(themes)}テーマ（急騰 {len(rows)}）"
    S = 'style="font-family:sans-serif;font-size:14px;line-height:1.55;color:#222"'
    out = [f"<div {S}>", f"<div style='font-size:16px;font-weight:bold'>二重エンジン レポート {d:%Y/%m/%d}</div>",
           f"<div style='color:#666;font-size:12px'>急騰・じわ上げ {len(rows)}銘柄 → 二重エンジン判定 {len(engine)}銘柄（{len(themes)}テーマ）</div>"]
    if note:
        out.append(f"<div style='background:#fff4d6;padding:6px 8px;margin:8px 0;font-size:12px'>{esc(note)}</div>")
    if heads:
        out.append("<div style='background:#fdecec;color:#a32d2d;padding:6px 8px;margin:10px 0'><b>向かい風 "
                   f"{len(heads)}件</b><br>")
        out += [f"<span style='font-size:12px'>{esc(r['theme'])}：{esc(r['name'])} {esc(r['reason'])}</span><br>" for r in heads]
        out.append("</div>")
    if themes:
        out.append("<div style='font-weight:bold;margin-top:12px'>今日のテーマ</div>")
    themes_by_name = {t["name"]: t for t in ledger.get("themes", {}).values()}
    for name, rs in sorted(themes.items(), key=lambda kv: -len(kv[1])):
        t = themes_by_name.get(name, {})
        fresh = rs[0].get("freshness", "")
        first = t.get("first_seen", "")
        est = "（推定）" if t.get("first_seen_estimated") else ""
        n_ev = len(t.get("events", []))
        out.append("<div style='border:1px solid #ddd;border-radius:6px;padding:8px;margin:6px 0'>"
                   f"<b>{esc(name)}</b> {len(rs)}銘柄　<span style='font-size:12px;color:#555'>"
                   f"{esc(rs[0]['type'])}・{esc(fresh)}</span><br>"
                   f"<span style='font-size:12px;color:#666'>初出 {esc(first)}{est}・記録 {n_ev}件</span>"
                   "<table style='width:100%;font-size:12px;margin-top:4px'>")
        for r in sorted(rs, key=lambda r: -r["ret"]):
            va = f"{r['va_ratio']:.1f}倍" if r.get("va_ratio") else "-"
            out.append(f"<tr><td><a href='{kabutan(r['code'])}'>{esc(r['code'])}</a> {esc(r['name'])}</td>"
                       f"<td style='text-align:right;color:#1d7a3e'>{r['ret']:+.1%}</td>"
                       f"<td style='text-align:right'>{esc(r['trigger'])}</td><td style='text-align:right'>{va}</td></tr>")
            out.append(f"<tr><td colspan='4' style='color:#666;padding-bottom:4px'>{esc(r['reason'])}</td></tr>")
        out.append("</table></div>")
    if not rows:
        out.append("<p>本日の該当銘柄はありませんでした。</p>")
    if others:
        out.append("<div style='font-size:12px;color:#666;margin-top:10px'>その他："
                   + "、".join(f"{esc(k)} {v}" for k, v in others.items()) + "</div>")
    out.append(f"<p style='font-size:12px'><a href='{SITE_URL}#day={d.isoformat()}'>詳しくはページで見る</a></p></div>")
    return subj, "\n".join(out)


def send_report(d: date, rows: list[dict], ledger: dict, note: str = ""):
    user, pw, to = (os.environ.get(k, "") for k in ("MAIL_USER", "MAIL_APP_PASSWORD", "MAIL_TO"))
    subj, body = build_html(d, rows, ledger, note)
    if not (user and pw and to):
        print("メールの設定（MAIL_USER / MAIL_APP_PASSWORD / MAIL_TO）がないので、送信を飛ばしました")
        return
    msg = MIMEText(body, "html", "utf-8")
    msg["Subject"], msg["From"], msg["To"] = subj, user, to
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as s:
        s.login(user, pw)
        s.sendmail(user, [x.strip() for x in to.split(",")], msg.as_string())
    print(f"メールを送信しました：{subj}")
