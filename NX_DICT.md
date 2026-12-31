# NX 辞書圧縮レイヤー（NX-D）v1（2026-12-31）

## 辞書の作り方（コーパスマイニング）
復元した CHA-X/PL テスト群の IR 命令列を走査し、頻出する命令 n-gram を数えた（命令言及107件）。
- `CAP_CALL → VERIFY → RET` が 8回（最頻の熟語）
- `U64_CONST → RET` 6回、`CALL → RET` 5回
- `LOAD_CONST ×2 → TOKEN_EQ`、`LOAD_CONST → TOKEN_EQ → RET` 3回
- `U64_CONST ×2`（定数ペア）4回

## 辞書 v1（§記法：`§<id>:<params>`、チェックサムは圧縮形に対して計算）
| id | 名前 | 展開 |
|---|---|---|
| §0 | cap_verify_ret | CAP_CALL; VERIFY; RET（宛先レジスタは1回だけ払う） |
| §1 | ret_const | U64_CONST; RET |
| §2 | const_pair_add | U64_CONST; U64_CONST; I64_ADD |
| §3 | load2_token_eq_ret | LOAD_CONST; LOAD_CONST; TOKEN_EQ; RET |
| §4 | call_ret | CALL; RET |

実装：`tools/nxdict.py`（展開→canonical NX→CXB1 の単一検証経路、IRからの貪欲最長一致圧縮 `compress_ir`、辞書はJSON化可能で版管理）
テスト：`tools/test_nxdict.py` 6/6 PASS（展開一致、CAP実行、roundtrip、構造化エラー）。全スイート 340件 PASS（skip26はz3/ortools）。

## 実測（cl100kトークン、小プログラム3件）
| ケース | NX | NX-D |
|---|---|---|
| 算術＋分岐＋CAP | 56 | 51 |
| CAP+VERIFY+RET | 21 | 17 |
| CAP×2＋定数RET | 40 | 39 |

## 正直な評価
- 小さいプログラムでは効果は小さい（マクロID＋引数の固定費が効く）。効くのは「同じレジスタを何度も書く熟語」と「プログラムが大きくなるほど増える反復」。
- 辞書は増やすほど圧縮率は上がるが、AI側の暗記負担（辞書を学習・想起するコスト）とトレードオフ。次に効くのは頻度に応じた可変長ID（頻出マクロほど短いID）と、実タスクのコーパスでの再マイニング。
- 最終勝敗はトークン数ではなく生成成功率ベンチで決める（EVOLUTION_NX.md の計画どおり）。
