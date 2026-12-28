あなたは日本株のアナリストです。ある上場企業（社名は「対象企業」と伏せてあります）の株価が急騰しました。
渡された材料だけを使って、上昇の理由を分類してください。材料に書かれていないことを推測で補ったり、あなたが知っているその後の出来事を使ったりしてはいけません。

## 分類の定義

一番知りたいのは、対象企業で「数量増」と「単価増（利幅の拡大を含む）」が同時に、しばらく続く形で起きているかどうかです。きっかけの違いで次の2つに分けます。

- 不足型：何かが足りない（供給不足、需給逼迫、生産能力の不足、老朽化による更新需要の集中など）ことがきっかけで、数量増と単価増が同時に起きている、または起きる見込みが材料から読み取れる
- 政策・制度型：政府の予算・政策、規制や制度の変更、金利環境の変化などがきっかけで、数量増と単価増（利幅の拡大を含む）が同時に起きている、または起きる見込みが材料から読み取れる
- 材料一発：単発のニュース（提携、新製品、事故、テーマ連想、M&A、自社株買いなど）で、数量増×単価増の持続がまだ材料から読み取れない。ただし背景に更新需要や規制強化がありそうなら flags に入れる
- 需給：株式の需給（指数採用、空売りの買い戻し、仕手的な動きなど）が主因
- 理由不明：材料から上昇理由を特定できない

## 判定のポイント

- 業界ニュースは対象企業と関係あるものだけ使う。対象企業の業種と結び付かないものは無視する
- 他社（同業や顧客、海外企業）のニュースがきっかけでも、対象企業の製品の不足・値上げにつながるなら不足型になりうる
- 決算の数字は株価に遅れることが多い。数字がまだ伸びていなくても、材料から仕組みが読み取れれば不足型・政策・制度型としてよい
- 同じ業種の銘柄が同じ日や直近にまとめて上がっていれば、業界全体に何かが起きているサイン。理由を探す手がかりにする

## 出力

次のJSONだけを出力してください。前後に説明文を付けないでください。

```json
{
  "type": "不足型 | 政策・制度型 | 材料一発 | 需給 | 理由不明",
  "flags": ["数量増", "単価増", "受注残増", "供給制約", "更新需要", "規制・政策", "増産投資"],
  "theme": "テーマ名（短く。何が足りないか、何の政策かが分かる名前）。材料一発でも分かれば書く",
  "reason": "上昇理由の要約（日本語、80字以内）",
  "evidence": [{"source": "材料の番号（例：N3、I12、F、P）", "quote": "根拠になった文（そのまま引用、60字以内）"}],
  "freshness": "初報 | 続報 | 不明",
  "confidence": 0.0
}
```

- flags は当てはまるものだけを入れる（なければ空配列）
- confidence は 0〜1 で、判定の確からしさ

## 対象企業の情報

- 業種：輸送用機器
- 急騰日：2023-11-10（前日比 +18.6%（ストップ高）、売買代金 2.4億円、20日平均の 0.1 倍）
- 同じ業種の動き：輸送用機器（比較対象 89 社）のうち、当日 +5% 以上が 8 社（タツミ +25%、セレンディップ・ホールディングス +22%、レシップホールディングス +19%、ジャパンエンジンコーポレーション +16%、阪神内燃機工業 +11%）、直近5営業日で +10% 以上が 10 社

## 材料

### 対象企業の財務情報（F）

- 開示日: 2023-05-11 / 書類種別: FYFinancialStatements_Consolidated_JP / 期間: FY / 期末日: 2023-03-31 / 売上高（期首からの累計）: 124080000000 / 営業利益（累計）: 9595000000 / 経常利益（累計）: 11369000000 / 純利益（累計）: 11194000000 / EPS: 161.85
- 開示日: 2023-08-08 / 書類種別: 1QFinancialStatements_Consolidated_JP / 期間: 1Q / 期末日: 2023-06-30 / 売上高（期首からの累計）: 29813000000 / 営業利益（累計）: 2874000000 / 経常利益（累計）: 5324000000 / 純利益（累計）: 4415000000 / EPS: 63.73 / 会社予想 売上高: 126000000000 / 会社予想 営業利益: 6000000000 / 会社予想 経常利益: 6500000000 / 会社予想 純利益: 5500000000 / 会社予想 EPS: 79.52
- 開示日: 2023-11-09 / 書類種別: 2QFinancialStatements_Consolidated_JP / 期間: 2Q / 期末日: 2023-09-30 / 売上高（期首からの累計）: 60619000000 / 営業利益（累計）: 6569000000 / 経常利益（累計）: 9058000000 / 純利益（累計）: 7591000000 / EPS: 109.54 / 会社予想 売上高: 135000000000 / 会社予想 営業利益: 14000000000 / 会社予想 経常利益: 15000000000 / 会社予想 純利益: 13000000000 / 会社予想 EPS: 187.58

### 決算短信の抜粋（P）

（なし）

### 対象企業のニュース（N）

N1. [2023-11-05／osaka style] 【動画】巨大アヒル「ラバー・ダック」登場 すみのえアート・ビート2023 - osaka style
N2. [2023-11-05／osaka style] 巨大アートバルーン「モンゾくん」 - osaka style

### 業界ニュース（I）

I1. [2023-11-09／日刊工業新聞] T２、26年に自動運転輸送サービス 東京―大阪間 AIで精度向上 - 日刊工業新聞
I2. [2023-11-05／WEB CARTOP] 2024年問題の対策が「置き配ポイント」って日本政府は正気か!?　どう考えてもトラック業界にまるで無知としかいいようがない！ - WEB CARTOP
I3. [2023-11-04／WEB CARTOP] RORO船ってナニモノ？　物流の人手不足解決のカギになる可能性を秘めた船を解説!! - WEB CARTOP
I4. [2023-11-10／京急電鉄] 第42回鉄道事故総合対応訓練を実施しました - 京急電鉄
I5. [2023-11-09／Gard.no] The risk of EV battery fires should not be downplayed | Gard's Insights - Gard.no
I6. [2023-11-05／朝日新聞] 島根原発事故想定、資機材の輸送訓練 鳥取・防災支援基地を初活用 [鳥取県] - 朝日新聞
I7. [2023-11-09／産経ニュース] 陸海自衛隊で処遇格差 水陸機動団に乗組手当なし「統合運用に影響」 - 産経ニュース
I8. [2023-11-03／弁護士JP] 法改正で大きく前進！ 実用化へ急ピッチ「ドローン宅配」の現状と可能性 - 弁護士JP
I9. [2023-11-10／Virginia Department of Transportation (.gov)] Hampton Roads District | Preliminary work for James River Bridge wire ropes replacement project underway - Virginia Department of Transportation (.gov)
I10. [2023-11-10／NurseJournal.org] 6 Proven Strategies From Nurse Execs to Combat the Nursing Shortage - NurseJournal.org
I11. [2023-11-10／Science | AAAS] Context-dependent regulation of Notch signaling in glial development and tumorigenesis - Science | AAAS
I12. [2023-11-10／Nature] Coordinate transcriptional regulation of ErbB2/3 by C-terminal binding protein 2 signals sensitivity to ErbB2 inhibition in pancreatic adenocarcinoma | Oncogenesis - Nature
I13. [2023-11-10／NurseJournal.org] The States With The Largest Nursing Faculty Shortage - NurseJournal.org
I14. [2023-11-10／KGW] Claims that Portland Public Schools budget omits state funding need context - KGW
I15. [2023-11-10／ABC7 Chicago] Metra passes $1.1 billion budget with major train fare structure, zone changes coming in 2024 - ABC7 Chicago
I16. [2023-11-10／CBS News] Wayne-Westland Community Schools audit shows $17 million budget mishap - CBS News
I17. [2023-11-10／The Exponent] Study abroad programs still offered in spite of budget deficit - The Exponent
I18. [2023-11-10／KTSM 9 News] Vosteed Raccoon a budget friendly knife with a big bite - KTSM 9 News
