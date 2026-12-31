# CHA-X/PL 復活計画（2026-12-31 ケンタ決定）

## 決定
- ゼロから新言語を作らず、ちゃ（dots）が2026年9月に作った CHA-X/PL を土台に復活させる。
- 正本リポジトリへの変更・pushはケンタ承認まで行わない。作業はこのローカル復元コピーで進める。

## 正本
- GitHub: dp8d9s-cloud/android-phone-bridge（private）、ブランチ `fold-localai-app`
- 入口: Issue #17 "CHA-X evolution — canonical history and expansion pointer"（open、最終更新2026-09-23、コメント31件）
- 仕様: fold-localai/docs/CHA_X_LANGUAGE_V0_1.md（約74KB）ほか docs/ 一式 → docs/ に復元済み
- 実装: fold-localai/tools/chax_pl_*.py、機械可読仕様: fold-localai/spec/chax_pl_*.json

## 実測した到達点（Issue #17コメントの記録）
- Higher IR v0.8: 209/209 PASS（Plan Invocation ABI）
- v0.9 DAG 232/232 → v1.0 Typed DAG 253/253 → v1.2 Per-Node Capability Grants 286/286
- v1.3〜v1.5: 副作用分類・確認エンベロープ・専門家コントラクト 346/346
- v1.6 Z3 363/363 → v1.7 SymPy 379/379 → v1.8 OR-Tools 397/397 → v1.9 Python pure 416/416 → v2.0 Verifier/Judge 436/436 PASS
- その後 Game Runtime G7 phase14（Visual Gameplay Gate）の途中で Desktop Commander 月間上限により停止（2026-09-23）。PLの新規記録はここで止まっている。

## 復活ステップ
1. [進行中] コア実装＋spec＋コアテストをローカルへ復元し、テストが今の環境で通るか実測する（＝「現状確認」の完了条件）
2. 結果をケンタへ報告。通らない部分は依存（z3/sympy/ortools等の専用venv）ごとに切り分ける
3. ちゃへ復活着手を掲示板で共有（報告係タビオ）
4. 次の開発候補（ケンタ判断）:
   - A: v1.0 freeze 残件（型・64bit算術/overflow・canonical bytecode・最小標準データ構造・compiler/runtime仕様確定）
   - B: AI生成向け canonical IR の短縮表記＋構造化エラー（位置・期待型・修復候補）を足し、Pythonとベンチ比較（成功率・総トークン・修復回数）
   - C: Game Runtime G7 phase14 の続き

## 設計の核（正本より）
- CHA-X = Compact Hidden Agent eXchange。自然言語の生成・解釈を機械通信から外す
- LLMは生shell/ADB/SSHを書かない。allowlistのAction ID＋型付き引数だけを選ぶ
- Validatorが副作用の前に必ず通る。権限は独立capability、未確認はfail-closed
- CHA-X本体は小さく・型付き・決定的・ベンチ駆動に保つ（"Make the intelligence above CHA-X smarter; keep CHA-X itself small"）
