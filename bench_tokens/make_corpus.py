#!/usr/bin/env python3
"""Generate the fixed token-counting corpus in corpus/.

The corpus is FIXED: bench_all counts cl100k tokens over these
exact files. Two families:

1. Bulk/JSON shapes (BENCH_BULK lineage): complete runnable
   programs over the JSON text {"a":10,"b":20,"c":30}; every
   program's result is verified = 60 here (NX-S on the reference
   VM, Python by exec) before its file is written, so the corpus
   can never silently rot into non-programs.
2. Speed-kernel specimens: the int / text / float kernels in
   NX-S and Blood form are copied verbatim from bench_speed/,
   bench_text/src/ and bench_float/src/; the Python equivalents
   are canonical hand-written versions of the same tasks.

Provenance: the bulk shapes are the canonical hand-written
equivalents documented in BENCH_BULK_20270101.md (the original
LLM samples from the generation benches were not archived).
This corpus measures token counts of fixed texts only — it is
NOT a live LLM generation benchmark.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
CORPUS = os.path.join(HERE, "corpus")
TOOLS = os.path.join(ROOT, "tools")
sys.path.insert(0, TOOLS)

from nx import with_checksum  # noqa: E402
from nxasm import assemble  # noqa: E402
from nxstack import compile_nxs_package  # noqa: E402
from chax_pl_vm import ChaXReferenceVm  # noqa: E402

REG = os.path.join(ROOT, "spec", "chax_web_registry.json")
J = '{"a":10,"b":20,"c":30}'
JN = '"{\\"a\\":10,\\"b\\":20,\\"c\\":30}"'


def run_nxs(src):
    pkg = compile_nxs_package(with_checksum(src), registry_path=REG)
    return ChaXReferenceVm().execute_package_bytes(pkg).return_value


def main():
    os.makedirs(CORPUS, exist_ok=True)
    files = {}

    # --- family 1: bulk/JSON shapes (all results must be 60) ---
    py_extract = ('import json\n'
                  'd = json.loads(\'%s\')\n'
                  'print(d["a"] + d["b"] + d["c"])\n' % J)
    py_sum = ('import json\n'
              'd = json.loads(\'%s\')\n'
              'print(sum(d.values()))\n' % J)
    for name, src in (("py_extract", py_extract), ("py_sum", py_sum)):
        ns = {}
        import io
        import contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            exec(src, ns)
        assert buf.getvalue().strip() == "60", (name, buf.getvalue())
        files[name + ".py"] = src

    nxs = {
        "nxs_long": 's1 %s jparse >0 <0 "a" mget <0 "b" mget + '
                    '<0 "c" mget + ret' % JN,
        "nxs_shorthand": 's1 %s jparse >0 <0 g"a" <0 g"b" + '
                         '<0 g"c" + ret' % JN,
        "nxs_mvals_loop": "s1 " + assemble(
            '%s jparse mvals >1 0 >2 0 >3 @l <3 <1 len lt ?@b '
            '<2 ret @b <2 <1 <3 get + >2 <3 1 + >3 j@l' % JN),
        "nxs_mvals_fold": 's1 %s jparse mvals 0 f17 fold ret '
                          'fn17.2 + ret' % JN,
        "nxs_mvals_sum": 's1 %s jparse mvals sum ret' % JN,
    }
    for name, src in nxs.items():
        result = run_nxs(src)
        assert result == 60, (name, result)
        files[name + ".nxs"] = with_checksum(src) + "\n"

    # --- family 2: speed-kernel specimens (verbatim copies) ---
    def copy(dst, src_path):
        files[dst] = open(src_path).read()

    copy("nxs_int.nxs", os.path.join(ROOT, "bench_speed",
                                     "bench_speed_mod.nxs"))
    copy("blood_int.blood", os.path.join(ROOT, "bench_speed",
                                         "main.blood"))
    copy("nxs_text.nxs", os.path.join(ROOT, "bench_text", "src",
                                      "text.nxs"))
    copy("blood_text.blood", os.path.join(ROOT, "bench_text", "src",
                                          "main.blood"))
    copy("nxs_float.nxs", os.path.join(ROOT, "bench_float", "src",
                                       "float.nxs"))
    copy("blood_float.blood", os.path.join(ROOT, "bench_float", "src",
                                           "main.blood"))
    files["py_int.py"] = (
        "acc = 0\n"
        "i = 1\n"
        "while i <= 2000000:\n"
        "    acc = (acc + i * 3) % 1000000007\n"
        "    i += 1\n"
        "print(acc)\n")
    files["py_text.py"] = (
        "parts = []\n"
        "for _ in range(3000):\n"
        "    parts.append(\"0123456789\")\n"
        "s = \"\".join(parts)\n"
        "print(len(s))\n")
    files["py_float.py"] = (
        "import math\n"
        "acc = 0.0\n"
        "i = 1\n"
        "while i <= 200000:\n"
        "    acc += math.sqrt(i)\n"
        "    i += 1\n"
        "print(acc)\n")

    for name, text in sorted(files.items()):
        open(os.path.join(CORPUS, name), "w").write(text)
        print("wrote", name, len(text.encode()), "bytes")
    print("corpus files:", len(files))


if __name__ == "__main__":
    main()
