"""nxfuzz — differential fuzzer for NX-S.

Generates random small programs (seeded, reproducible), runs each on
the Python VM, the JS runtime and the C AOT binary, and reports any
disagreement. This is the safety net that lets the language improve
autonomously: a semantic drift in any runtime shows up here before it
shows up anywhere else.

    python3 nxfuzz.py --count 60 --seed 20261231

All shapes return either an int or a text; traps must agree too.
"""
from __future__ import annotations

import argparse
import json
import random
import subprocess
import sys
import os
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from nx import with_checksum
from nxstack import compile_nxs_package
from chax_pl_vm import ChaXReferenceVm, ChaXText, ChaXVmTrap
from nxasm import assemble
from nxc import transpile

CHUNKS = ["ab", "xyz", "あい", "hello", "Q7", "日本語", "aa"]


def gen(rng: random.Random):
    shape = rng.choice(["int", "list", "text", "call", "textret", "bits", "float", "json", "jstr", "try", "rx", "join", "splitget", "edge", "edgefold", "mapbulk", "agg"])
    if shape == "int":
        a, b = rng.randint(2, 9), rng.randint(0, 50)
        m = rng.choice([97, 1000, 1000003])
        n = rng.randint(5, 60)
        src = assemble(
            f"0 >0 0 >1 @loop <1 {n} lt ?@body <0 ret "
            f"@body <0 <1 {a} * + {b} + {m} mod >0 <1 1 + >1 j@loop")
        return src, "int"
    if shape == "list":
        n = rng.randint(3, 25)
        src = assemble(
            "lst >2 0 >1 @loop <1 " + str(n) + " lt ?@body j@sort "
            "@body <2 <1 37 * 11 + 100 mod psh drp <1 1 + >1 j@loop "
            "@sort <2 sort >2 0 >3 0 >4 "
            "@sloop <3 <2 len lt ?@sbody j@done "
            "@sbody <4 <2 <3 get <3 1 + * + >4 <3 1 + >3 j@sloop "
            "@done <4 ret")
        return src, "int"
    if shape == "text":
        chunk = rng.choice(CHUNKS)
        k = rng.randint(2, 12)
        p = rng.randint(0, 3)
        src = assemble(
            f'"" >0 0 >1 @loop <1 {k} lt ?@body <0 tlen ret '
            f'@body <0 "{chunk}" cat >0 <1 1 + >1 j@loop')
        # fold the char code in for a second variant via tlen only here;
        # char coverage comes from textret/slice tests in the suite.
        _ = p
        return src, "int"
    if shape == "textret":
        chunk = rng.choice(CHUNKS)
        k = rng.randint(1, 6)
        src = assemble(
            f'"" >0 0 >1 @loop <1 {k} lt ?@body <0 ret '
            f'@body <0 "{chunk}" cat >0 <1 1 + >1 j@loop')
        return src, "text"
    if shape == "bits":
        core = rng.choice([
            "<0 <1 band", "<0 <1 bor", "<0 <1 bxor",
            "<0 <1 3 band shl", "<0 <1 3 band shr",
            "<0 <1 le", "<0 <1 ne",
        ])
        n = rng.randint(5, 50)
        src = assemble(
            f"7 >0 0 >1 @loop <1 {n} lt ?@body <0 ret "
            f"@body {core} 1000003 mod >0 <1 1 + >1 j@loop")
        return src, "int"
    if shape == "float":
        a, d1 = rng.randint(1, 9), rng.randint(0, 9)
        b, d2 = rng.randint(2, 9), rng.randint(0, 9)
        c = rng.randint(0, 9)
        e = rng.randint(2, 5)
        src = (f"{a}.{d1} {b}.{d2} f/ {c}.5 f+ {e} i2f f* fstr ret")
        return src, "text"
    if shape == "json":
        n1, n2, n3 = (rng.randint(0, 50) for _ in range(3))
        lit = ('"{\\"a\\":[' + f"{n1},{n2},{n3}" + '],\\"b\\":7}"')
        src = (lit + ' jparse >0 <0 "a" mget >1 '
               "<1 0 get <1 1 get + <1 2 get + ret")
        return src, "json-int"
    if shape == "jstr":
        n = rng.randint(0, 999)
        src = f'map >0 <0 "k" {n} set "s" "v" set jstr ret'
        return src, "json-text"
    if shape == "mapbulk":
        # v2.20: mvals / mkeys in insertion order; sums stay int so
        # the three backends compare on one scalar (C skips json-*).
        n1, n2, n3 = (rng.randint(0, 50) for _ in range(3))
        src = (f'map >0 <0 "a" {n1} set "b" {n2} set "c" {n3} set '
               "mvals >1 <1 0 get <1 1 get + <1 2 get + "
               "<0 mkeys len + ret")
        return src, "json-int"
    if shape == "agg":
        # v2.21: dedicated sum and generic fold (stdlib add / mul)
        # must agree VM/JS. C is skipped for this kind: both ops are
        # outside the C charter and rejected with NxError by design.
        n1, n2, n3 = (rng.randint(0, 50) for _ in range(3))
        which = rng.randrange(3)
        if which == 0:
            src = f"lst {n1} psh {n2} psh {n3} psh sum ret"
        elif which == 1:
            src = (f"lst {n1} psh {n2} psh {n3} psh 0 f17 fold ret"
                   " fn17.2 + ret")
        else:
            src = (f"lst {n1} psh {n2} psh {n3} psh 1 f18 fold ret"
                   " fn18.2 * ret")
        return src, "agg-int"
    if shape == "try":
        k = rng.choice([0, 3, 7])
        src = assemble(
            f"try@h 100 {k} / >0 endtry <0 ret @h drp 777 ret")
        return src, "try-int"
    if shape == "rx":
        pat = rng.choice([r"\\d+", r"[a-z]+", r"^ab", r"a.c",
                          r"(xy)+", r"\\s"])
        text = "".join(rng.choice("abcxy 12") for _ in range(12))
        src = f'"{text}" "{pat}" rxf ret'
        return src, "rx-int"
    if shape == "join":
        parts = ["".join(rng.choice("abc") for _ in range(rng.randint(1, 4)))
                 for _ in range(rng.randint(1, 5))]
        pushes = " ".join(f'"{p}" psh' for p in parts)
        src = f'lst {pushes} "-" join ret'
        return src, "text"
    if shape == "edge":
        # i64 boundary values through registers (no folding): only
        # operations whose exact result stays in i64, so the VM's
        # exact arithmetic, the C wrap arithmetic and JS Numbers
        # (all values here are exactly representable) must agree.
        MIN = "-9223372036854775808"
        B = "4611686018427387904"
        s = rng.randint(0, 63)
        # JS Numbers have 1024-wide spacing near 2**63, so the
        # deltas use multiples of 1024 and mod uses 2: every result
        # stays exactly representable in all three runtimes.
        src = rng.choice([
            f"{MIN} >0 <0 1024 + ret",
            f"{MIN} >0 <0 -1024 - ret",
            f"{MIN} >0 <0 {s} shr ret",
            f"{MIN} >0 <0 2 / ret",
            f"{MIN} >0 <0 2 mod ret",
            f"{MIN} >0 <0 -1 band ret",
            f"{MIN} >0 <0 0 bor ret",
            f"{B} >0 <0 {B} eq ret",
            f"{B} >0 <0 {B} lt ret",
            f"{B} >0 <0 1 * ret",
            f"1 {s} shl ret",
            f"{MIN} 0 lt ret",
        ])
        return src, "int"
    if shape == "edgefold":
        # Adjacent-literal folds at the i64 boundary: the folder
        # wraps (v2.17), so VM and C must agree. JS is excluded
        # (Number cannot represent these magnitudes exactly).
        # NOTE: INT64_MIN / -1 and INT64_MIN * -1 are excluded: the
        # operands reach the op through the 0 N - synthesis (no fold),
        # and the VM's exact arithmetic (2**63) cannot be represented
        # by the C AOT's wrapping i64. Known residual divergence,
        # documented in the v2.17 spec.
        src = rng.choice([
            "9223372036854775807 1 + ret",
            "9223372036854775807 2 * ret",
            "4611686018427387904 4 * ret",
            "-9223372036854775808 -1 - ret",
        ])
        return src, "edgefold"
    if shape == "splitget":
        words = ["".join(rng.choice("abcxyz") for _ in range(rng.randint(1, 3)))
                 for _ in range(rng.randint(2, 4))]
        joined = ",".join(words)
        idx = rng.randrange(len(words))
        return f'"{joined}" "," split {idx} get ret', "text"
    # call
    c = rng.randint(1, 99)
    k = rng.randint(3, 30)
    src = assemble(
        f"1 >0 0 >1 @loop <1 {k} lt ?@body <0 ret "
        f"@body <0 cl1.1 >0 <1 1 + >1 j@loop")
    src += f" fn1.1 dup * {c} + 1000003 mod ret"
    return src, "int"


def norm_py(v):
    if isinstance(v, ChaXText):
        return ("text", str(v))
    if isinstance(v, list):
        return ("list", [norm_py(x)[1] for x in v])
    return ("int", v)


def run_python(src):
    try:
        vm = ChaXReferenceVm(max_steps=10 ** 7)
        out = vm.execute_package_bytes(
            compile_nxs_package(with_checksum("s1 " + src)))
        return norm_py(out.return_value)
    except ChaXVmTrap:
        return ("trap", None)
    except Exception as e:  # compile errors etc.
        return ("error", type(e).__name__)


def run_js_batch(programs):
    harness = r"""
import { runProgram } from "NEXUS_PATH";
import { readFileSync } from "fs";
const programs = JSON.parse(readFileSync(process.argv[2], "utf8"));
const out = [];
for (const src of programs) {
  try {
    const r = runProgram(src, { maxSteps: 10000000 });
    if (typeof r === "number")
      out.push(["int", Number.isSafeInteger(r) ? r : BigInt(r).toString()]);
    else if (Array.isArray(r)) out.push(["list", r]);
    else out.push(["text", r.s]);
  } catch { out.push(["trap", null]); }
}
console.log(JSON.stringify(out));
"""
    harness = harness.replace(
        "NEXUS_PATH", os.path.join(os.path.dirname(
            os.path.abspath(__file__)), "nxs.mjs"))
    with tempfile.TemporaryDirectory() as d:
        inp = os.path.join(d, "in.json")
        js = os.path.join(d, "h.mjs")
        json.dump([with_checksum("s1 " + s) for s, _ in programs], open(inp, "w"))
        open(js, "w").write(harness)
        r = subprocess.run(["node", js, inp], capture_output=True,
                           text=True, timeout=300)
        if r.returncode != 0:
            raise RuntimeError("node harness failed: " + r.stderr[:400])
        return [tuple(x) for x in json.loads(r.stdout)]


def run_c(src, kind):
    try:
        c = transpile(with_checksum("s1 " + src))
    except Exception as e:
        return ("error", type(e).__name__)
    with tempfile.TemporaryDirectory() as d:
        cpath, exe = os.path.join(d, "p.c"), os.path.join(d, "p")
        open(cpath, "w").write(c)
        cc = subprocess.run(["gcc", "-O2", "-fwrapv", "-o", exe, cpath, "-lm"],
                            capture_output=True, text=True, timeout=120)
        if cc.returncode != 0:
            return ("error", "gcc")
        r = subprocess.run([exe], capture_output=True, text=True,
                           timeout=60)
        if r.returncode == 3:
            return ("trap", None)
        if r.returncode != 0:
            return ("error", f"exit {r.returncode}")
        line = r.stdout.strip()
        if kind == "int":
            return ("int", int(line))
        return ("text", line)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", type=int, default=60)
    ap.add_argument("--seed", type=int, default=20261231)
    ap.add_argument("--skip-c", action="store_true")
    args = ap.parse_args()

    rng = random.Random(args.seed)
    programs = [gen(rng) for _ in range(args.count)]
    js_results = run_js_batch(programs)
    bad = 0
    for i, ((src, kind), js) in enumerate(zip(programs, js_results)):
        py = run_python(src)
        js_v = js[1]
        if js[0] == "int" and isinstance(js_v, str):
            js_v = int(js_v)
        js_n = (js[0], js_v)
        results = {"py": py, "js": js_n}
        if kind == "edgefold":
            del results["js"]
        if not args.skip_c and not kind.startswith(("json", "try", "rx", "agg")):
            results["c"] = run_c(src, "int" if kind == "edgefold" else kind)
        vals = set(results.values())
        if len(vals) != 1:
            bad += 1
            print(f"MISMATCH #{i} kind={kind}")
            print("  src:", src)
            for name, v in results.items():
                print(f"  {name}: {v}")
    print(f"fuzz: {args.count} programs, seed {args.seed}, "
          f"mismatches: {bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
