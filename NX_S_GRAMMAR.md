# NX-S 文法・仕様（統合版、v2.3時点）

CHA-X/PL の生成面。実行面は正本 CHA-X（CXB1/CXM1/CXP1＋権限境界）が担う。
この文書が NX-S の現在の正本仕様（復活作業場ローカル）。

## 全体形
`s1 <item> <item> ... #<chk>`
- chk = `#` より前の文字列（末尾スペースを除く）の全バイト合計 mod 1296 を base36 2文字で書いたもの
- アイテムは半角スペース区切り。文字列リテラル `"..."` の中だけスペース可（`"` 自体は含められない）

## 値の型
- INT（u64/i64）
- TOKEN：識別子専用（`^[-A-Za-z0-9._:+]{1,48}$`）。キー・ID・capability引数はこれ
- TEXT（v2.2）：任意の文字列。文書・HTML・ユーザー入力はこれ。トークン用の場所へ暗黙に流れない（混同はトラップ）
- RESULT：capability の結果オブジェクト
- LIST / MAP（v2.1）：VMローカル専用。capability の引数には渡せない

## アイテム一覧
| 記法 | 意味 | スタック |
|---|---|---|
| `123` | 整数リテラルを push | +1 |
| `"..."` | TEXT リテラルを push（パッケージ形式でのみ可） | +1 |
| `^<i>` | 定数プール i 番を push（TOKEN等） | +1 |
| `+ - * /` | 算術（a op b） | -1 |
| `eq lt` | 整数比較 → 1/0 | -1 |
| `teq` | TOKEN 等価 | -1 |
| `xeq` | TEXT 等価 | -1 |
| `t2u` | TOKEN（10進文字列）→ 整数 | 0 |
| `dup drp swp` | 複製／破棄／交換 | +1/-1/0 |
| `<n` / `>n` | 名前付きレジスタ n（0〜15）の読み／書き | +1/-1 |
| `j<t>` | アイテム t へ跳ぶ | 0 |
| `?<t>` | 条件を pop し、非0なら t へ | -1 |
| `cap<n>` | capability 呼出（ns, act, 引数n個の順に push 済みのものを使う。ns/act はリテラル必須） | -n-1 |
| `ver` | 結果を検証（pop しない） | 0 |
| `rc cf` | 結果 → 結果コード／確信度に置換 | 0 |
| `dg` | 結果とキー（リテラルで push した定数ID）→ delta 値 | -1 |
| `val` | 結果 → その値に置換（v2.2） | 0 |
| `chk` | チェックポイント | 0 |
| `trp<c>` | コード c でトラップ | 0 |
| `ret` | top を返して終了 | -1 |
| `lst` / `psh` | リスト作成／末尾追加 | +1/-1 |
| `get` / `len` | リスト取得／長さ | -1/0 |
| `map` / `set` | マップ作成／代入 | +1/-2 |
| `mget` / `has` | マップ取得／有無 | -1/-1 |
| `cat` / `join` | TEXT 連結／リスト結合 | -1/-1 |
| `str` | 整数 → 10進 TOKEN | 0 |
| `txt` | TOKEN → TEXT（v2.3） | 0 |
| `esc` | TEXT の HTML エスケープ | 0 |
| `cl<f>.<n>` | 関数 f を引数 n 個で呼ぶ（v2.3） | -n+1 |
| `fn<f>.<n>` | 関数 f（引数 n 個）の定義開始（v2.3） | — |

## 静的検証（コンパイラが落とすもの）
- チェックサム不一致
- スタック深さ：負にならない／ジャンプ先で深さが一致する
- capability の ns/act がリテラルでない／レジストリ外
- 関数定義の重複、引数17個以上
- 文字列リテラルがあるのに単体形式（CXB1）でコンパイルしようとした場合

## 関数（v2.3）
- 先頭がメイン（関数0・引数0）。`fn1.2` 以降が関数定義
- 引数はレジスタ 0..n-1 に入り、スタックの初期値として見える
- 再帰可（VM の呼出深さ上限でトラップ）
- **スタックスロットは位置固定**：同じ深さの値は、どの経路から来ても同じレジスタに入る。合流点での取り違えは構造的に起きない（v2.3 で旧アロケータの silent な誤答を修正）

## 実行時の安全（VM側）
- 誤用は全部トラップ：型混同・範囲外・キー無し・上限超過（リスト/マップ 4,096 要素、TEXT 演算 32,768 文字）
- ステップ予算で無限ループを遮断
- capability は allowlist 外を呼べない。VERIFY・権限境界は正本 CHA-X のまま

## Web プロファイル（v2.2）
- ホスト capability（ns7 act1 HOST_REQUEST、読取専用）がリクエストマップ {method, path: TEXT, query: マップ} を返す
- プログラムは応答マップ {status, body: TEXT, type?} を返す
- ホスト側で応答を検証（status 範囲、本文 64KB、Content-Type 厳密形）。違反とトラップは汎用500

## v2.4 追加（Web入力）
| アイテム | 意味 |
|---|---|
| `num` | TEXT を厳密パースして u64 化（1〜19桁の数字のみ、それ以外はトラップ） |

## Additions after the first draft

- `mod` (v2.5): truncating modulo, pair of `/`. Zero divisor traps.
- `tlen` / `tchar` / `tslice` (v2.6): TEXT length (code points), code
  point at index, substring. All bounds strict: out-of-range traps.
- `sort` (v2.7): ascending sorted copy of an int list; non-int traps.
- `split` (v2.7): TEXT split by TEXT separator -> list of TEXT. Empty
  separator traps; >4096 parts traps.
- Host capabilities beyond HOST_REQUEST (v2.7, web registry 7/2, 7/3):
  `7 2 cap0 val` = HOST_RANDOM (non-negative random int, host-granted),
  `7 3 cap0 val` = HOST_TIME (unix seconds). Hosts that do not grant
  them trap; the language core stays deterministic.
- Authoring: write @labels and resolve them with tools/nxasm.py;
  reuse verified functions from tools/nxstdlib.py (fn10 min, fn11 max,
  fn12 clamp, fn13 Park-Miller step). Audit any package with
  tools/nxdis.py.
- v2.8: `ne` `le` `not`, bitwise `band` `bor` `bxor` `shl` `shr`
  (shift counts 0..63, else trap), `find` (TEXT substring -> code-point
  index or -1), `pop` / `rev` for lists, `mlen` / `mdel` for maps
  (missing key traps), and negative integer literals (`-16`).
- v2.9 FLOAT: literals with a decimal point (`1.5`, `-0.25`). Strictly
  typed: `f+` `f-` `f*` `f/` (zero divisor traps), `flt` `feq`,
  conversions `i2f` / `f2i` (truncate; NaN/inf/out-of-range traps),
  `fsqrt` (negative traps), `fstr` (canonical 6-decimal trimmed text).
- v2.10 JSON: `jparse` (TEXT -> value; null->0, bool->1/0, integral
  numbers -> INT, others -> FLOAT, objects -> MAP), `jstr` (value ->
  TEXT). Literal escapes: `\"` and `\\` work inside "..." literals.
- v2.11: `tsort` (TEXT list sort), `sw{ v @t ... * @d }` switch sugar.
- v2.12: `try@label` / `endtry` — one-shot trap handlers; the handler
  block is entered with trap code 1 on the stack.
- v2.13: `f<id>` pushes a function id, `clv<argc>` calls indirectly;
  nxasm imports: `use:min` + `cl@min.2`.
- v2.14: `rxf` — linear-time regex search (no backtracking, no ReDoS).
- v2.16 TEXT BUILDER: `bnew` (0x6E) pushes a fresh mutable builder;
  `badd` (0x6F) appends a TEXT chunk in place (builder total capped
  at 1,048,576 chars; non-builder / non-TEXT operands trap); `bfin`
  (0x70) snapshots the builder into an immutable TEXT (result over
  32,768 chars traps; the builder stays usable afterwards). Builders
  follow the list/map family: reference-copied by MOV and never valid
  where TEXT/TOKEN/INT is required, so they cannot cross a capability
  boundary.
- v2.18 LIST_SET: `lset` (0x71) — stack [..., list, index, value] ->
  [..., list]; writes in place (aliases see the mutation, like
  `psh`); the index must satisfy 0 <= i < len, otherwise trap.

## v2.17 hardening

- Integer literals must fit in i64 ([-2^63, 2^63-1]); anything else
  is a compile error (nxstack) or a Trap (JS / fast-JS). nxstack
  constant folding wraps ADD/SUB/MUL/DIV results into i64 so a
  folded program computes exactly what the C AOT computes. The
  base CHA-X VM keeps its exact-arithmetic register model (its
  HIR layer compiles its own range checks); NX-S enforces i64
  discipline at its own layer.
- Call depth is capped at 64 on every backend (main counts as
  depth 1), matching the reference VM. The C AOT checks a depth
  counter at every call site (trap 252); the JS runtimes count
  in callFn and convert any escaping RangeError into a Trap.
- JSON_PARSE rejects nesting deeper than 128 and strings or keys
  with lone surrogates; -2^63 is accepted as a JSON integer.
- Known residual divergences (documented, accepted): runtime
  INT64_MIN / -1 and INT64_MIN * -1 (VM exact 2^63 vs C wrapped
  INT64_MIN); JS Number precision above 2^53 (bit ops and shifts
  stay exact via BigInt).
- Unknown escapes in text literals (e.g. \q) drop the backslash
  on all runtimes ('aqb'); only \" and \\ are special.

## v2.19 (Round 15)

- Map shorthand sugar (compiler-level, no new opcodes): `g"k"` /
  `s"k"` / `h"k"` / `d"k"` fuse a literal key with `mget` / `set` /
  `has` / `mdel`. Stack effects: `g"k"` [map] -> [value],
  `s"k"` [map, value] -> [map], `h"k"` [map] -> [0/1],
  `d"k"` [map] -> [map]. The key resolves through the same literal
  pool as "..." literals and the emitted instructions are exactly
  MAP_GET / MAP_SET / MAP_HAS / MAP_DEL, so semantics (including
  the VM's SAFE_TOKEN key rule on MAP_SET) are identical to the
  long forms. A key is one whitespace-free token: keys containing
  spaces use the long form. Supported by nxstack and nxs.mjs (and
  therefore nxsa); nxfast's charter does not include maps.
- Trap diagnostics: uncaught trap messages now name the faulting
  instruction. Reference VM: the existing `at pc=N` gains an
  `[op=NAME]` suffix (e.g. `division by zero at pc=2 [op=I64_DIV]`).
  nxs.mjs: an `[item N: tok]` suffix (source item index and token).
  Only the message text changed; try/endtry handlers still receive
  exactly code 1 (v2.12 contract). Compile-time errors were already
  structured (`NXE@<index>: stmt/expected/got/fix`).
- nxfast TEXT charter: the fast JS runner now also executes TEXT
  literals and `cat` / `tlen` / `tchar` / `tslice` / `xeq` with
  nxs.mjs semantics, as long as TEXT stays on the stack. Named
  registers and call arguments remain numeric in nxfast: storing a
  TEXT value or passing one as a call argument traps there (nxs.mjs
  and the VM accept both). List/map/JSON/regex remain outside the
  fast charter and are rejected at decode time.
- nxs.mjs `jparse` now wraps parsed strings in TEXT (TextVal),
  matching the reference VM and nxsa.mjs; previously they came back
  as bare JS strings and TEXT consumers (esc/cat/xeq/tlen/split)
  trapped on them in the sync runtime only.

## v2.20 (Round 16)

- Bulk map access: `mvals` (MAP_VALUES, 0x72) — stack [map] ->
  [list of values, insertion order]; `mkeys` (MAP_KEYS, 0x73) —
  stack [map] -> [list of keys, insertion order]. The operand must
  be a map, otherwise trap. The result is a fresh list; its elements
  are references (the LIST_GET aliasing rule). Key elements keep
  their type: int keys stay int, token keys stay TEXT. Implemented
  in the reference VM and nxs.mjs (nxsa inherits by derivation);
  the C AOT backend rejects them like every MAP_* op, and nxfast's
  charter does not include maps. Rationale: bench round 2's T4 loss
  was the missing counterpart of Python's .values()/.keys() bulk
  access; see spec/chax_pl_isa_v2_20_extension.json.
  Worked examples (verified by tools/test_nxr22.py):
  `s1 map "a" 3 set "b" 4 set mvals ret` -> [3, 4];
  `s1 map "a" 3 set "b" 4 set mkeys ret` -> ["a", "b"]
  (the keys come back as a TEXT list, in insertion order).

## v2.21 (Round 17)

- Aggregation: `fold` (FOLD, 0x74) — stack [list, init, fid] ->
  [result]: a generic left fold. The fid (pushed with `f<n>`, v2.13)
  must name a function of exactly 2 arguments; acc starts as init
  and is replaced by fn(acc, element) for each element of a
  snapshot of the list, in order. Element calls run at call depth+1
  on the shared step budget, exactly like `clv` (CALL_IND), so the
  depth (64) and step limits bound the fold, and a trap inside the
  callee propagates to the caller (whose `try` may catch it). An
  empty list yields init with no calls. `sum` (LIST_SUM, 0x75) —
  stack [list] -> [int]: the dedicated integer aggregate; every
  element must be an int (bool excluded, the `sort` discipline),
  otherwise trap; the empty list sums to 0. The stdlib gains fn17
  `add` and fn18 `mul` as fold staples (`mvals 0 f17 fold`), also
  callable as `cl@add.2` / `cl@mul.2`. Implemented in the reference
  VM and nxs.mjs (nxsa inherits by derivation); the C AOT backend
  rejects both with NxError (FOLD is an indirect call, LIST_SUM is
  interpreter-only like TEXT_JOIN / TEXT_SPLIT), and nxfast's
  charter does not include lists. Rationale: v2.20 made enumeration
  possible but the sum still needed a hand-written loop (64 tokens
  vs Python's 31 for sum(d.values())); see
  spec/chax_pl_isa_v2_21_extension.json.
  Worked examples (verified by tools/test_nxr22.py):
  `s1 lst 1 psh 2 psh 3 psh 4 psh sum ret` -> 10;
  `s1 map "a" 3 set "b" 4 set mvals 0 f17 fold ret` (with the
  fn17 stdlib section linked in) -> 7; the same fold over an
  empty list yields the init value with no callee calls.
- Stdlib round 3 (Round 20, no new opcodes): fn19 `repeat`
  (TEXT, n) -> TEXT — n copies concatenated (`cl@repeat.2`);
  n <= 0 yields the empty text, and the result is bounded by the
  TEXT cap, so oversize repeats trap inside `cat`. fn20
  `index_of` (list, v) -> first index of v, or -1
  (`cl@index_of.2`); int elements only — TEXT elements trap at
  `eq` (fail-closed) on every runtime since Round 22 aligned
  the JS comparison ops with the VM. For TEXT substring search
  use `find` (v2.8) instead.

## Round 22 (small details; no new opcodes)

- JS comparison parity: `eq` / `lt` / `ne` / `le` in nxs.mjs
  (and in nxfast's general loop) now trap on any non-number
  operand — TEXT, list or map — exactly like the reference VM's
  `_require_int`. Before this round they silently compared JS
  objects (`===` / `<`) and returned 0/1. Numeric behavior is
  unchanged; the int/float separation trap remains the one
  documented JS asymmetry (JS numbers conflate the two).
  nxfast's numeric-only loop is untouched (its values are
  numbers by construction).
- Stdlib round 4 (no new opcodes): fn21 `isqrt` (n) ->
  floor(sqrt(n)) for n >= 0 (`cl@isqrt.1`); a binary search
  using the overflow-free form mid <= n / mid; negative input
  traps. fn22 `sign` (x) -> -1 / 0 / 1 (`cl@sign.1`).
- Web hosts: a program trap is now answered with HTTP 400 and
  a short sanitized reason (`bad request: ...`, trap message
  with pc/opcode diagnostics stripped, at most 80 chars) in
  both the demo-site Worker handler and nxweb.py; genuine host
  internal errors remain a generic 500. Fail-closed is
  unchanged: a trapping program still produces no page.
