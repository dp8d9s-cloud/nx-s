#!/usr/bin/env python3
"""Weak-model generation bench (Round 21, item A).

Model: gpt-5.4-nano via the custom.openai connector (smallest chat model
in the live catalog; AMD TokenLab was verified expired on 2027-01-01).
Design mirrors BENCH_GEN_20261231 round 1: 8 tasks x 3 formats
(Python / NX-S / Blood) x 2 samples, judged mechanically.
Run with the bench-venv python (has tiktoken for cl100k counting).
"""
import json
import os
import re
import sys
import time
import urllib.request

sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dynamic_credentials import add_surrogate_to_request  # noqa: E402

import judge  # noqa: E402
import tasks as taskmod  # noqa: E402

MODEL = "gpt-5.4-nano"
TEMPERATURE = 0.8
MAX_TOKENS = 2000
SAMPLES = 2
HERE = os.path.dirname(os.path.abspath(__file__))

NXS_SHEET = """NX-S is a stack-machine language for AI code generation. A program is a single line:
  s1 <item> <item> ... <item>
Items are separated by single spaces. The LAST item of the main program is usually `ret`, which returns the top of the stack as the program's result. Do NOT append any checksum (no `#xx`); the harness adds it.

Items:
- Integer literal: `123`, `-16` (pushes the value)
- Text literal: `"abc"` (pushes a text value; may contain spaces)
- Arithmetic (pop b, pop a, push a OP b): `+` `-` `*` `/` `mod`  (division and mod by zero are errors)
- Comparisons (push 1 or 0): `eq` `lt` `le` `ne`
- Stack: `dup` (duplicate top), `drp` (drop top), `swp` (swap top two)
- Registers 0-15: `>n` pops the top into register n; `<n` pushes register n. Example: `>0` stores into register 0, `<0` loads it.
- Jumps: items are numbered from 0 in order (the first item after `s1` is item 0). `j<t>` jumps to item t. `?<t>` pops a value and jumps to item t if it is nonzero. IMPORTANT: the stack depth must be exactly the same on every path that reaches the same item, or the program is rejected.
- Functions: after the main program's `ret`, you may define functions as `fn<f>.<argc>` followed by the function's items, ending with `ret`. Call with `cl<f>.<argc>` (arguments are already on the stack). Inside a function, the arguments start in registers 0..argc-1 AND as the initial stack contents (first argument deepest). Recursion is allowed. Function ids start at 1 (the main program is function 0).
- Lists: `lst` pushes a new empty list. `psh`: stack [list, value] -> [list] (appends value). `get`: [list, index] -> [value]. `len`: [list] -> [list, length]. `sum`: [list] -> [sum of its int elements]. `sort`: [list] -> [sorted copy].
- Text: `cat`: [text, text] -> [concatenated text]. Builder: `bnew` pushes an empty text builder; `badd`: [builder, text] -> [builder] (appends); `bfin`: [builder] -> [text].

Worked example (sum of 1..10 = 55). Register 0 = i, register 1 = acc:
  s1 1 >0 0 >1 <0 10 le ?9 j18 <1 <0 + >1 <0 1 + >0 j4 <1 ret
Item indices: 0:`1` 1:`>0` 2:`0` 3:`>1` 4:`<0` 5:`10` 6:`le` 7:`?9` 8:`j18` 9:`<1` 10:`<0` 11:`+` 12:`>1` 13:`<0` 14:`1` 15:`+` 16:`>0` 17:`j4` 18:`<1` 19:`ret`.
Items 4-6 test i <= 10; item 7 jumps to the body at 9 if true; item 8 jumps to the exit at 18 if false; items 9-16 are the body; item 17 loops back."""

BLOOD_SHEET = """Blood is a small statically-typed language (version 0.0.25). You write ONE file, main.blood, for a package named `bench` (the package.blood file is provided by the harness; do not write it). The file starts with the line:
  namespace bench
Then function definitions. The entry point must be exactly:
  pub fn main() needs { std.sys.Stdio } fails { std.sys.IoError } {
      ...
  }
Rules:
- Variables: `let x: u64 = 0` declares; later assignment is `x = x + 1` (no `let`). Types used here: `u64` (unsigned 64-bit int) and `str`.
- Statements are separated by newlines. No semicolons.
- `while cond { ... }` loop. `if cond { a } else { b }` is an expression.
- Functions: `pub fn square(x: u64) -> u64 { x * x }` — the last expression is the return value (no `return` keyword needed). Recursion is allowed.
- Printing: `std.sys.Stdio.write_out(std.text.show(x))?` prints a number (std.text.show converts a value to str). `std.sys.Stdio.write_out(s)?` prints a str directly. Print a newline with `std.sys.Stdio.write_out("\\n")?`. The trailing `?` is required on write_out calls inside main.
- Arrays: `let a = [3u64, 1, 4]` (the first element needs the `u64` suffix). Index with `a[i]`. Length is a method call: `a.len()`.
- Strings: there is NO `+` operator for str. Build strings with interpolation: `"${s}-ab"` inserts the value of s (any expression may go inside ${...}).
Example:
  namespace bench

  pub fn main() needs { std.sys.Stdio } fails { std.sys.IoError } {
      let s: u64 = 0
      let i: u64 = 1
      while i <= 10 {
          s = s + i
          i = i + 1
      }
      std.sys.Stdio.write_out(std.text.show(s))?
      std.sys.Stdio.write_out("\\n")?
  }"""

PY_SHEET = """Write a complete Python 3 program. It must print the result to stdout: just the result value on its own line, nothing else."""

SHEETS = {"python": PY_SHEET, "nxs": NXS_SHEET, "blood": BLOOD_SHEET}
FENCE_LANG = {"python": "python", "nxs": "", "blood": "blood"}


def build_prompt(fmt: str, spec: str) -> str:
    return (
        f"{SHEETS[fmt]}\n\n"
        f"Task: {spec}\n\n"
        "Output ONLY the code, inside a single markdown code block. "
        "No explanations, no extra text."
    )


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise RuntimeError("redirect refused")


def chat(prompt: str) -> dict:
    payload = {
        "model": MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": TEMPERATURE,
        "max_tokens": MAX_TOKENS,
    }
    req = urllib.request.Request(
        "https://api.openai.com/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    add_surrogate_to_request(req, "custom.openai", allowed_hosts=["api.openai.com"])
    with urllib.request.build_opener(NoRedirect()).open(req, timeout=180) as r:
        return json.loads(r.read())


def extract(fmt: str, text: str) -> str:
    m = re.search(r"```[a-zA-Z0-9]*\n(.*?)```", text, re.DOTALL)
    code = m.group(1) if m else text
    code = code.strip()
    if fmt == "nxs":
        i = code.find("s1")
        if i > 0:
            code = code[i:]
        # strip a trailing checksum if the model added one anyway
        code = re.sub(r"\s#[0-9a-z]{2}\s*$", "", code)
        # normalise newlines outside string literals to spaces
        out, in_str, esc = [], False, False
        for ch in code:
            if in_str:
                out.append(ch)
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            elif ch == '"':
                in_str = True
                out.append(ch)
            elif ch == "\n":
                out.append(" ")
            else:
                out.append(ch)
        code = "".join(out).strip()
    if fmt == "blood" and not code.startswith("namespace"):
        code = "namespace bench\n\n" + code
    return code


def main() -> int:
    import tiktoken
    enc = tiktoken.get_encoding("cl100k_base")
    results = []
    only = sys.argv[1] if len(sys.argv) > 1 else None
    for fmt in ("python", "nxs", "blood"):
        if only and fmt != only:
            continue
        for t in taskmod.TASKS:
            for s in range(SAMPLES):
                prompt = build_prompt(fmt, t["spec"])
                rec = {"format": fmt, "task": t["id"], "sample": s}
                try:
                    resp = chat(prompt)
                    content = resp["choices"][0]["message"]["content"] or ""
                    rec["usage"] = resp.get("usage", {})
                except Exception as e:
                    rec.update(status="api_error", detail=str(e)[:200], code="")
                    results.append(rec)
                    print(f"{fmt} {t['id']} s{s}: API ERROR {e}", flush=True)
                    continue
                code = extract(fmt, content)
                rec["code"] = code
                rec["code_tokens_cl100k"] = len(enc.encode(code))
                if not code:
                    rec.update(status="extract_fail", detail="empty")
                else:
                    st, det = judge.JUDGES[fmt](code, t["expected"])
                    rec.update(status=st, detail=det)
                results.append(rec)
                print(f"{fmt} {t['id']} s{s}: {rec['status']} "
                      f"({rec.get('code_tokens_cl100k', 0)} tok)", flush=True)
                time.sleep(0.3)
    out = os.path.join(HERE, "results.json")
    with open(out, "w") as f:
        json.dump({"model": MODEL, "temperature": TEMPERATURE,
                   "samples": SAMPLES, "results": results}, f, indent=1,
                  ensure_ascii=False)
    print("wrote", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
