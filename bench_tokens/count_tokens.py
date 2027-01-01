#!/usr/bin/env python3
"""Count cl100k tokens over the FIXED corpus in corpus/.

Run with the workspace bench-venv (tiktoken):
    ~/workspace/cha-x-pl-revival/bench-venv/bin/python count_tokens.py

Scope (explicit): this counts tokens of fixed, archived program
texts. It is NOT a live LLM generation benchmark — no model is
sampled. The historical generation benches (BENCH_GEN,
BENCH_GEN2, BENCH_BLOOD2) measured live samples; this counter
exists so the token axis stays reproducible after those samples
are gone.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CORPUS = os.path.join(HERE, "corpus")

try:
    import tiktoken
except ModuleNotFoundError:
    print("tiktoken not available; use bench-venv python",
          file=sys.stderr)
    return_ = 2
    raise SystemExit(return_)

enc = tiktoken.get_encoding("cl100k_base")


def main():
    rows = []
    for name in sorted(os.listdir(CORPUS)):
        text = open(os.path.join(CORPUS, name)).read()
        rows.append((name, len(text.encode()),
                     len(enc.encode(text))))
    for name, b, t in rows:
        print(f"{name:22s} bytes={b:5d} tokens(cl100k)={t:4d}")
    d = dict((n, t) for n, _, t in rows)
    print()
    print(f"extract: Python {d['py_extract.py']} vs "
          f"NX-S shorthand {d['nxs_shorthand.nxs']} "
          f"(long form {d['nxs_long.nxs']})")
    print(f"sum:     Python {d['py_sum.py']} vs "
          f"NX-S sum {d['nxs_mvals_sum.nxs']} "
          f"(fold {d['nxs_mvals_fold.nxs']}, "
          f"loop {d['nxs_mvals_loop.nxs']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
