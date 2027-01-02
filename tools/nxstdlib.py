"""NX-S standard library: small, verified functions with fixed ids.

AI authors should not re-derive min/max/clamp/PRNG by hand every time
(each re-derivation is a fresh chance to err). Include these sections
in a module and call them: cl10.2 (min), cl11.2 (max), cl12.3 (clamp),
cl13.1 (Park-Miller next — seed must be in 1..2147483646), cl14.1
(abs), cl15.2 (gcd), cl16.2 (pow), cl17.2 (add), cl18.2 (mul),
cl19.2 (repeat), cl20.2 (index_of), cl21.1 (isqrt),
cl22.1 (sign).
"""
from nxasm import assemble_items

STDLIB = [
    ("fn10", ["fn10.2"] + assemble_items([  # min(a, b)
        ">6",
        "dup", "<6", "lt", "?@small",
        "<6", "ret",
        "@small", "ret",
    ])),
    ("fn11", ["fn11.2"] + assemble_items([  # max(a, b)
        ">6",
        "dup", "<6", "swp", "lt", "?@big",
        "<6", "ret",
        "@big", "ret",
    ])),
    ("fn12", ["fn12.3"] + assemble_items([  # clamp(x, lo, hi)
        ">7",
        "cl11.2",
        "<7",
        "cl10.2",
        "ret",
    ])),
    ("fn13", ["fn13.1"] + assemble_items([  # Park-Miller PRNG step
        "48271", "*", "2147483647", "mod",
        "ret",
    ])),
    ("fn14", ["fn14.1"] + assemble_items([  # abs(x)
        "dup", "0", "lt", "?@neg",
        "j@pos",
        "@neg", "0", "swp", "-",
        "@pos", "ret",
    ])),
    ("fn15", ["fn15.2"] + assemble_items([  # gcd(a, b), b >= 0
        ">9", ">8",
        "@loop", "<9", "0", "ne", "?@body",
        "<8", "ret",
        "@body", "<8", "<9", "mod", ">10",
        "<9", ">8", "<10", ">9", "j@loop",
    ])),
    ("fn16", ["fn16.2"] + assemble_items([  # pow(base, exp), exp >= 0
        ">9", ">8", "1", ">10",
        "@loop", "<9", "0", "le", "?@done",
        "<10", "<8", "*", ">10",
        "<9", "1", "-", ">9", "j@loop",
        "@done", "<10", "ret",
    ])),
    # v2.21 fold staples: with `fold` (FOLD) these give list
    # aggregation in one item — `mvals 0 f17 fold`. Also callable
    # directly as cl17.2 / cl@add.2.
    ("fn17", ["fn17.2"] + assemble_items([  # add(a, b)
        "+", "ret",
    ])),
    ("fn18", ["fn18.2"] + assemble_items([  # mul(a, b)
        "*", "ret",
    ])),
    # Round 20 (R9, carried from the original R5 sketch): text/list
    # staples expressed in plain NX-S — no new opcodes. repeat is a
    # cat loop, so the TEXT cap (32,768 chars) bounds the result and
    # oversize repeats trap fail-closed inside TEXT_CONCAT.
    # index_of is int-element only: `eq` traps on TEXT elements
    # (fail-closed) on every runtime since Round 22 aligned the
    # JS comparison ops with the VM. Use `find` for TEXT
    # substring search.
    ("fn19", ["fn19.2"] + assemble_items([  # repeat(text, n), n <= 0 -> ""
        ">9", ">8",
        '""', ">10",
        "@loop", "<9", "0", "le", "?@done",
        "<10", "<8", "cat", ">10",
        "<9", "1", "-", ">9", "j@loop",
        "@done", "<10", "ret",
    ])),
    ("fn20", ["fn20.2"] + assemble_items([  # index_of(list, v) -> index or -1
        ">9", ">8",
        "0", ">10",
        "@loop", "<10", "<8", "len", "lt", "?@body",
        "-1", "ret",
        "@body", "<8", "<10", "get", "<9", "eq", "?@found",
        "<10", "1", "+", ">10", "j@loop",
        "@found", "<10", "ret",
    ])),
    # Round 22: numeric staples, still plain NX-S (no new opcodes).
    # isqrt is a binary search over [lo, hi) with the overflow-free
    # comparison mid <= n / mid; negative input traps via trp1.
    ("fn21", ["fn21.1"] + assemble_items([  # isqrt(n) -> floor(sqrt(n))
        ">8",
        "<8", "0", "lt", "?@neg",
        "0", ">9",
        "<8", "1", "+", ">10",
        "@loop", "<9", "1", "+", "<10", "lt", "?@body",
        "<9", "ret",
        "@body", "<9", "<10", "+", "2", "/", ">11",
        "<11", "<8", "<11", "/", "le", "?@up",
        "<11", ">10", "j@loop",
        "@up", "<11", ">9", "j@loop",
        "@neg", "trp1",
    ])),
    ("fn22", ["fn22.1"] + assemble_items([  # sign(x) -> -1 / 0 / 1
        ">6",
        "<6", "0", "lt", "?@neg",
        "<6", "0", "eq", "?@zero",
        "1", "ret",
        "@neg", "-1", "ret",
        "@zero", "0", "ret",
    ])),
]

STDLIB_SECTIONS = [items for _name, items in STDLIB]

# Name registry for the assembler's import system (v2.13):
# `use:min` pulls the section in, `cl@min.2` calls it by name.
STDLIB_NAMES = {
    "min": (10, 2),
    "max": (11, 2),
    "clamp": (12, 3),
    "prng": (13, 1),
    "abs": (14, 1),
    "gcd": (15, 2),
    "pow": (16, 2),
    "add": (17, 2),
    "mul": (18, 2),
    "repeat": (19, 2),
    "index_of": (20, 2),
    "isqrt": (21, 1),
    "sign": (22, 1),
}
STDLIB_BY_ID = {fid: items for (_name, items), fid in
                zip(STDLIB, [10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20,
                             21, 22])}
