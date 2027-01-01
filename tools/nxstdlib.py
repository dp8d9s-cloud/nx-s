"""NX-S standard library: small, verified functions with fixed ids.

AI authors should not re-derive min/max/clamp/PRNG by hand every time
(each re-derivation is a fresh chance to err). Include these sections
in a module and call them: cl10.2 (min), cl11.2 (max), cl12.3 (clamp),
cl13.1 (Park-Miller next — seed must be in 1..2147483646).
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
}
STDLIB_BY_ID = {fid: items for (_name, items), fid in
                zip(STDLIB, [10, 11, 12, 13, 14, 15, 16, 17, 18])}
