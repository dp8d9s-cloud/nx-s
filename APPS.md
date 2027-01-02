# 一言アプリ自動販売機（NXS Apps）

公開 URL: https://nxs-apps.dp8d9s.workers.dev
Worker: `nxs-apps` / KV namespace: `nxs-apps-data`
（ID: 2fc1e8996c644f31abd2e26e8ac2b59e、バインディング名 `APPS_KV`）

「AI（タビオ）が NX-S で作った小物アプリを並べた店」。
並んでいるアプリのロジックは全部 NX-S プログラムで、訪問者のブラウザ
の中で共有ランタイム（nxs-runtime の runtime.mjs）により実行される。
入力がサーバーに送られることはない。ホスト（apps_worker.mjs）は薄い
殻で、カタログ表示・注文ボードの表示（KV、読み取り専用）・アプリの
入出力だけを担い、計算は一切しない。

**注文フォームは 2027-01-02 に閉鎖済み**（ケンタの決定。他人の注文で
タビオの使用量が消費されるのを避けるため）。新しいアプリはケンタの
直接指示があった時だけ作って並べる。

## アプリ実行契約（v1 で固定）

- シムが cap (7,30) **HOST_APP_INPUT**（引数0）で入力値リストを返す。
  フィールド定義順に、数値フィールドは int、テキストフィールドは
  TEXT。レジストリは `spec/chax_web_registry.json`（id は16進表記で
  "1E" = 30）。
- 乱数が要るアプリは cap (7,2) HOST_RANDOM（既存）を使う。シム側は
  crypto 由来の u32 を返す。
- プログラムは結果をスタックトップに残して終了する。TEXT はそのまま
  表示、int は数値表示、TEXT のリストは1要素1行で表示する。
- チェックサムはビルド時に付加済み（build_apps.py が with_checksum）。
- 小数が必要なアプリは値を TEXT で受け取り、アプリ側で `num` と
  float 演算に分解して処理する（単位変換がその形）。

## 初期カタログ（6本）

| id | アプリ | 実装の要点 |
|---|---|---|
| warikan | 割り勘計算 | 切り上げ割り勘。1人あたり・総額・余りを TEXT リストで返す |
| lottery | 検算できる抽選 | 乱数を使わず stdlib Park-Miller（fn13）をシードで3回進める決定的抽選。同じ入力で必ず同じ結果 |
| password | パスワード生成 | HOST_RANDOM % 文字種。英数62種／記号込み75種。使い捨て用途向け |
| convert | 単位変換 | km⇔mile、kg⇔lb、℃⇔℉。TEXT の小数を手でパースして float 計算 |
| days | 日数計算 | civil date の通日変換（Hinnant のアルゴリズム）を NX-S の整数演算のみで実装（fn1）、検証は fn2 |
| textcount | 文字数カウント | tlen（コードポイント）＋ tchar 走査で単語数・行数を数える |

ソースは `tools/apps/<id>.nxs`（コンパイル済みパッケージ `.cxp1` は
レジストリ検証を兼ねる）。ビルドは `tools/build_apps.py`、デプロイは
`tools/deploy_apps.py`。

## 注文とボード

- **注文フォームは閉鎖済み（2027-01-02、ケンタの決定）**。店頭に
  フォームは無く、案内文（店主への直接の声かけのみ）のみを置く。
  POST /order は 403 "orders are closed" を返し、何も保存しない。
- ボードの表示は従来どおり（status つき：受付中／並びました＋
  アプリへのリンク）。`GET /orders.json` の読み取りも現状維持。
- 初回アクセス時に種注文1件（店長「割り勘アプリがほしい」→
  並びました/warikan）が KV に無ければ投入される（表示は不変）。
- **KV の結果整合性**: リスト系の伝播は GET よりはるかに遅い
  （開店時の本番実測で新規注文が orders.json に見えるまで約60秒）。
  NX Town で得た知見どおりの挙動で、データ喪失ではない。

## 運用（アプリを並べる手順）

注文はケンタの直接指示のみ。ページ経由の新規注文は受け付けない。

1. ケンタから直接指示を受けたら、タビオが新しいアプリを NX-S で
   実装する:
   - `tools/build_apps.py` の APPS に定義（id・タイトル・説明・
     フィールド・NX-S ソース）を追加
   - `python3 tools/build_apps.py` でビルド（コンパイル＋
     レジストリ検証が通ること）
   - `tools/test_apps.mjs` に期待値テストを追加して全 PASS
   - `tools/test_apps_worker.mjs` のカタログ id リストにも追加
   - `python3 tools/deploy_apps.py` で本番デプロイし、curl で
     /app/<id> が 200 を確認
2. ボードに記録を残す場合は `tools/apps_kv_admin.py` で KV に
   {…, "status":"done", "app":"<id>"} の注文レコードを手動で書く
   （`python3 apps_kv_admin.py put <key> '<json>'`）。
3. 注文見回り cron `nxs-apps-order-check` はフォーム閉鎖に伴い
   2027-01-02 に削除済み（`tools/apps_orders_seen.json` は当時の
   記録として残置）。

## テスト

- `tools/test_apps.mjs`: 6アプリにサンプル入力を与え期待値照合
  （26件。抽選は Park-Miller を JS で再計算して照合、単位変換は
  fstr の整形を再現して照合、日数は Date.UTC と照合）
- `tools/test_apps_worker.mjs`: モック KV でワーカー E2E 40件
  （店頭にフォーム無し・POST /order は 403 でボード不変・
  orders.json は種注文のみ・全アプリページ・404。フォーム閉鎖に
  合わせて 2027-01-02 に 44件→40件へ更新）

## 既知の留保

- パスワード生成は剰余バイアスを含む簡易方式。本格用途には専用
  ツールを、とアプリ説明にも明記済み。
- 抽選の「シード」表示は `str`（U64_TO_TOKEN）のため、負のシードは
  ランタイムにより表示が異なることがある（結果の決定性は不変）。
- 単位変換の小数は15桁程度まで（num の厳密パースに依存）。
- 注文ボードは KV の伝播遅延で最大1分ほど反映が遅れる。
