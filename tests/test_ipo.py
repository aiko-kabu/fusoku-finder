import pandas as pd
import pytest

from ipo import docs_reader, jpx, rules, vault

L = "/listing/stocks/new/x-att/12"
HTML = f"""<table><tr><th>上場日</th><th>仮条件（円）</th></tr>
<tr><td rowspan="2">2026/12/09<br>（2026/11/06）</td><td rowspan="2"><a href="https://nota.com/">ＮＯＴＡ（株）</a><br><a href="https://youtu.be/x ">代表者インタビュー</a></td><td><a href="#">673A</a></td><td><a href="{L}NOTA-Outlinet.pdf">PDF</a></td><td><a href="{L}NOTA-k.pdf"></a></td><td>1,390～1,430</td><td>5,080.8</td><td>100</td></tr>
<tr><td>グロース</td><td><a href="{L}NOTA-1s.pdf"></a><a href="{L}NOTA-1ts.pdf"></a></td><td></td><td>1,430</td><td>12,216.6(OA2,594.6)</td><td><a href="{L}NOTA.pdf"></a></td></tr>
<tr><td rowspan="2">2027/01/20<br>（2026/12/20）</td><td rowspan="2">テスト（株）*</td><td>999A</td><td></td><td></td><td>-</td><td>-</td><td>100</td></tr>
<tr><td>スタンダード</td><td></td><td></td><td>-</td><td>1,000</td><td></td></tr></table>"""


def test_parse():
    a, b = jpx.parse(HTML)
    assert (a["code"], a["name"], a["market"], a["price"]) == ("673A", "NOTA", "グロース", 1430)
    assert (a["listing_date"], a["approval_date"], a["band"]) == ("2026-12-09", "2026-11-06", [1390, 1430])
    assert (a["new_shares"], a["sell_shares"], a["oa_shares"]) == (5080800, 12216600, 2594600)
    assert a["docs"]["report"].endswith("NOTA-1s.pdf")
    assert b["price"] is None and b["band"] is None and b["new_shares"] == 0 and b["sell_shares"] == 1000000
    a["info"] = {"shares_at_listing": 79898000, "holders": [{"kind": "vc", "pct": 5.57}]}
    f = docs_reader.figures(a)
    assert round(f["raise_yen"] / 1e8, 1) == 284.5 and round(f["mktcap_yen"] / 1e8, 1) == 1142.5
    assert docs_reader.figures(b)["raise_yen"] is None


def bars(rows):
    return pd.DataFrame([dict(zip(("Date", "o", "h", "l", "c"), (f"2025-01-{i + 1:02d}", *r))) for i, r in enumerate(rows)])


def test_drawdown_take_profit():
    # 高値100 → 60で買い、50で買い、平均 2/(1/60+1/50)=54.545、+20%=65.45で利確
    b = bars([(90, 100, 90, 95), (95, 95, 65, 70), (70, 70, 58, 59), (55, 55, 49, 52), (60, 70, 60, 69)])
    t = rules.sim_drawdown(b, [.4, .5, .6], .2, None, 60, 1, "2025-12-31")
    assert t["why"] == "利確" and t["fills"] == 2
    # 3日目は寄り70→指値60で約定、4日目は寄り55→指値50で約定
    assert t["ret"] == pytest.approx(65.4545 * (1 / 60 + 1 / 50) / 2 - 1, abs=1e-4)
    assert t["ret_plan"] == pytest.approx(t["ret"] * 2 / 3)


def test_drawdown_stop_is_plan_based():
    # 1回分だけ買った状態で予定額の10%の損失 = 60×(1-0.3)=42
    b = bars([(90, 100, 90, 95), (62, 62, 59, 60), (41, 41, 40, 40)])
    t = rules.sim_drawdown(b, [.4, .5, .6], .2, .1, 60, 1, "2025-12-31")
    assert t["why"] == "損切り" and t["ret"] == pytest.approx(41 / 60 - 1) and t["ret_plan"] == pytest.approx((41 / 60 - 1) / 3)


def test_unfinished_and_late_are_excluded():
    b = bars([(90, 100, 90, 95), (62, 62, 59, 60)])
    assert rules.sim_drawdown(b, [.4], .2, None, 60, 1, "2025-12-31") is None
    assert rules.sim_drawdown(b, [.4], .2, None, 0, 1, "2025-01-01") is None


def test_progress():
    p = rules.progress({"op": "80", "ordinary": "", "net": "90"}, {"op": "100", "ordinary": "", "net": "100"})
    assert p["min"] == .8
    assert rules.progress({"op": 5, "net": 5}, {"op": -1, "net": 1}) is None
    assert rules.in_listing_year("2026-04-10", "2025-04-01", "2026-03-31", 45)
    assert not rules.in_listing_year("2025-03-10", "2025-04-01", "2026-03-31", 45)
    b = bars([(100, 101, 99, 100), (100, 120, 100, 118), (130, 131, 129, 130)])
    assert rules.sim_progress(b, "2025-01-01", "2025-01-02", None)["ret"] == pytest.approx(.3)


def test_sections():
    t = "第1【事業の内容】........... 5\n第3【株主の状況】........... 9\n【事業の内容】当社は旅館です\n第3【株主の状況】山田 50%"
    assert "旅館" in docs_reader.section(t, "事業の内容", 30)
    assert "山田" in docs_reader.section(t, "株主の状況", 30, last=True)
    t = "3.ロックアップについてをご参照ください。" + "あ" * 1000 + "3 ロックアップについて 売出人は元引受契約締結日から上場日後180日目までの期間"
    assert "180日目" in docs_reader.lockup_section(t)


def test_vault():
    box = vault.seal({"a": "株"}, "pw")
    assert vault.unseal(box, "pw") == {"a": "株"} and vault.unseal(box, "x") is None
