#!/usr/bin/env python3
"""Same program in 3 representations: Python / CHA-X-PL HIR(JSON) / NX dense.
Counts bytes and cl100k tokens (proxy tokenizer; final numbers need the target model's tokenizer).
Program semantics (identical in all three):
  a=7; b=5; c=a+b; if c==12: r = CAP read(ns=1, act=20, arg='Z'); return r  else: trap(1)
"""
import json, subprocess, sys

PYTHON = '''def main(cap):
    a = 7
    b = 5
    c = a + b
    if c == 12:
        return cap.read(namespace=1, action=20, args=["Z"])
    raise Trap(1)
'''

HIR = {
    "kind": "structured_program",
    "version": "0.3",
    "bindings": [
        {"name": "a", "const_u64": 7},
        {"name": "b", "const_u64": 5},
        {"name": "c", "op": "u64_add", "lhs": "a", "rhs": "b"},
    ],
    "condition": {"op": "u64_eq", "lhs": "c", "value": 12},
    "then": {"kind": "verified_read", "namespace": 1, "action": 20,
             "args": ["Z"], "value_kind": "token", "failure_trap_code": 1},
    "else": {"kind": "trap", "code": 1},
}
HIR_JSON = json.dumps(HIR, separators=(",", ":"))

# NX dense (per EVOLUTION_NX.md): positional, 1-symbol ops, no keys/whitespace.
# header 'x1' ; K=const, +=add, ==eq-branch ?, C=cap read, R=return, T=trap ; ';' stmt sep, '#' checksum slot
import sys; sys.path.insert(0, "/home/hatch/workspace/cha-x-pl-revival/tools")
from nx import with_checksum
# final grammar: a=7,b=5,c=a+b; c==12 -> const 12 in K3, eq into r4, JMP_IF to cap read
NX = with_checksum("x1;K0=7;K1=5;+2,0,1;K3=12;=4,2,3;?4,8;T1;C5,1,20,0,1;R5")

def count(s):
    out = subprocess.run(["/tmp/tokvenv/bin/python", "-c",
        "import tiktoken,sys; e=tiktoken.get_encoding('cl100k_base'); print(len(e.encode(sys.argv[1])))", s],
        capture_output=True, text=True)
    return len(s.encode()), int(out.stdout.strip())

for name, s in [("Python", PYTHON), ("HIR-JSON", HIR_JSON), ("NX-dense", NX)]:
    b, t = count(s)
    print(f"{name:9s} bytes={b:4d} tokens(cl100k)={t:4d}")
print()
print("NX string:", NX)
print("HIR string:", HIR_JSON)
