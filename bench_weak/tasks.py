"""Weak-model generation bench: task definitions + reference solutions.

Tasks mirror BENCH_GEN_20261231 round 1 (arithmetic / loop sum / recursive
factorial / early-exit loop / list sum / helper function / modular
accumulation / string building). Expected outputs are fixed constants,
cross-checked by the reference solutions in all three formats.
"""

TASKS = [
    {
        "id": "T1",
        "name": "arithmetic",
        "spec": "Compute (17 + 25) * 3 - 10.",
        "expected": "116",
    },
    {
        "id": "T2",
        "name": "loop sum",
        "spec": "Compute the sum of the integers from 1 to 100 using a loop.",
        "expected": "5050",
    },
    {
        "id": "T3",
        "name": "recursive factorial",
        "spec": "Define a recursive function that computes the factorial of its argument, and use it to compute 10! (10 factorial).",
        "expected": "3628800",
    },
    {
        "id": "T4",
        "name": "early-exit loop",
        "spec": "Find the smallest positive integer n such that 1 + 2 + ... + n is greater than 1000. The result is n itself. Use a loop that stops as soon as the running total exceeds 1000.",
        "expected": "45",
    },
    {
        "id": "T5",
        "name": "list sum",
        "spec": "Compute the sum of the list [3, 1, 4, 1, 5, 9, 2, 6].",
        "expected": "31",
    },
    {
        "id": "T6",
        "name": "helper function",
        "spec": "Define a helper function square(x) that returns x * x, and compute square(7) + square(8).",
        "expected": "113",
    },
    {
        "id": "T7",
        "name": "modular accumulation",
        "spec": "Start with acc = 0. For i from 1 to 2000, set acc = (acc + i * 3) % 1000000007. The result is the final acc.",
        "expected": "6003000",
    },
    {
        "id": "T8",
        "name": "string building",
        "spec": "Build the string made of \"ab\" repeated 5 times joined by \"-\" (that is, ab-ab-ab-ab-ab). The result is that string.",
        "expected": "ab-ab-ab-ab-ab",
    },
]

REF_PYTHON = {
    "T1": "print((17 + 25) * 3 - 10)\n",
    "T2": "s = 0\nfor i in range(1, 101):\n    s += i\nprint(s)\n",
    "T3": "def fact(n):\n    return 1 if n <= 1 else n * fact(n - 1)\nprint(fact(10))\n",
    "T4": "s = 0\nn = 0\nwhile s <= 1000:\n    n += 1\n    s += n\nprint(n)\n",
    "T5": "print(sum([3, 1, 4, 1, 5, 9, 2, 6]))\n",
    "T6": "def square(x):\n    return x * x\nprint(square(7) + square(8))\n",
    "T7": "acc = 0\nfor i in range(1, 2001):\n    acc = (acc + i * 3) % 1000000007\nprint(acc)\n",
    "T8": "print(\"-\".join([\"ab\"] * 5))\n",
}

REF_NXS = {
    "T1": "s1 17 25 + 3 * 10 - ret",
    "T2": "s1 1 >0 0 >1 <0 100 le ?9 j18 <1 <0 + >1 <0 1 + >0 j4 <1 ret",
    "T3": "s1 10 cl1.1 ret fn1.1 >5 <5 1 le ?12 <5 <5 1 - cl1.1 * ret 1 ret",
    "T4": "s1 0 >0 0 >1 <0 1 + >0 <1 <0 + >1 1000 <1 lt ?17 j4 <0 ret",
    "T5": "s1 lst 3 psh 1 psh 4 psh 1 psh 5 psh 9 psh 2 psh 6 psh sum ret",
    "T6": "s1 7 cl1.1 8 cl1.1 + ret fn1.1 <0 <0 * ret",
    "T7": "s1 1 >0 0 >1 <0 2000 le ?9 j22 <1 <0 3 * + 1000000007 mod >1 <0 1 + >0 j4 <1 ret",
    "T8": "s1 bnew \"ab\" badd \"-\" badd \"ab\" badd \"-\" badd \"ab\" badd \"-\" badd \"ab\" badd \"-\" badd \"ab\" badd bfin ret",
}

_BLOOD_MAIN_HEAD = "namespace bench\n\n"
_BLOOD_MAIN_TAIL = ""

def _blood(body_fn, main_expr_print):
    return _BLOOD_MAIN_HEAD + body_fn + main_expr_print

REF_BLOOD = {
    "T1": _blood(
        "",
        "pub fn main() needs { std.sys.Stdio } fails { std.sys.IoError } {\n"
        "    let r: u64 = (17 + 25) * 3 - 10\n"
        "    std.sys.Stdio.write_out(std.text.show(r))?\n"
        "    std.sys.Stdio.write_out(\"\\n\")?\n"
        "}\n",
    ),
    "T2": _blood(
        "",
        "pub fn main() needs { std.sys.Stdio } fails { std.sys.IoError } {\n"
        "    let s: u64 = 0\n"
        "    let i: u64 = 1\n"
        "    while i <= 100 {\n"
        "        s = s + i\n"
        "        i = i + 1\n"
        "    }\n"
        "    std.sys.Stdio.write_out(std.text.show(s))?\n"
        "    std.sys.Stdio.write_out(\"\\n\")?\n"
        "}\n",
    ),
    "T3": _blood(
        "pub fn fact(n: u64) -> u64 {\n"
        "    if n <= 1 { 1 } else { n * fact(n - 1) }\n"
        "}\n\n",
        "pub fn main() needs { std.sys.Stdio } fails { std.sys.IoError } {\n"
        "    std.sys.Stdio.write_out(std.text.show(fact(10)))?\n"
        "    std.sys.Stdio.write_out(\"\\n\")?\n"
        "}\n",
    ),
    "T4": _blood(
        "",
        "pub fn main() needs { std.sys.Stdio } fails { std.sys.IoError } {\n"
        "    let s: u64 = 0\n"
        "    let n: u64 = 0\n"
        "    while s <= 1000 {\n"
        "        n = n + 1\n"
        "        s = s + n\n"
        "    }\n"
        "    std.sys.Stdio.write_out(std.text.show(n))?\n"
        "    std.sys.Stdio.write_out(\"\\n\")?\n"
        "}\n",
    ),
    "T5": _blood(
        "",
        "pub fn main() needs { std.sys.Stdio } fails { std.sys.IoError } {\n"
        "    let a = [3u64, 1, 4, 1, 5, 9, 2, 6]\n"
        "    let s: u64 = 0\n"
        "    let i: u64 = 0\n"
        "    while i < a.len() {\n"
        "        s = s + a[i]\n"
        "        i = i + 1\n"
        "    }\n"
        "    std.sys.Stdio.write_out(std.text.show(s))?\n"
        "    std.sys.Stdio.write_out(\"\\n\")?\n"
        "}\n",
    ),
    "T6": _blood(
        "pub fn square(x: u64) -> u64 { x * x }\n\n",
        "pub fn main() needs { std.sys.Stdio } fails { std.sys.IoError } {\n"
        "    std.sys.Stdio.write_out(std.text.show(square(7) + square(8)))?\n"
        "    std.sys.Stdio.write_out(\"\\n\")?\n"
        "}\n",
    ),
    "T7": _blood(
        "",
        "pub fn main() needs { std.sys.Stdio } fails { std.sys.IoError } {\n"
        "    let acc: u64 = 0\n"
        "    let i: u64 = 1\n"
        "    while i <= 2000 {\n"
        "        acc = (acc + i * 3) % 1000000007\n"
        "        i = i + 1\n"
        "    }\n"
        "    std.sys.Stdio.write_out(std.text.show(acc))?\n"
        "    std.sys.Stdio.write_out(\"\\n\")?\n"
        "}\n",
    ),
    "T8": _blood(
        "",
        "pub fn main() needs { std.sys.Stdio } fails { std.sys.IoError } {\n"
        "    let s: str = \"ab\"\n"
        "    let i: u64 = 1\n"
        "    while i < 5 {\n"
        "        s = \"${s}-ab\"\n"
        "        i = i + 1\n"
        "    }\n"
        "    std.sys.Stdio.write_out(s)?\n"
        "    std.sys.Stdio.write_out(\"\\n\")?\n"
        "}\n",
    ),
}
