#!/usr/bin/env python3
"""Build both sides of the integer bench into bench_speed/bin/.

NX-S side: tools/nxc.py transpiles bench_speed_mod.nxs (the
`mod`-idiom kernel, v2.5) to C in --runs mode: fn0 is called
REPS=20 times and the int results are summed. Compiled with
gcc -O3 -fwrapv (the documented C AOT convention). A
-march=native variant is built as a secondary data point.

Blood side: blood build --release (Blood 0.0.25's standard
release mode), entry nxbench.main; its own main runs the kernel
20 times and accumulates. The prebuilt nxbench_bin at the
bench_speed/ root is the historical Blood binary and is left
untouched; this script builds a fresh one from the same sources.

Both bench binaries must print TOTAL = 59,160,000
(20 reps x kernel result 2,958,000).
"""
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "bin")
TOOLS = os.path.join(HERE, "..", "tools")
BLOOD = os.path.expanduser("~/workspace/blood-test/blood-0.0.25/blood")
REPS = 20

sys.path.insert(0, TOOLS)
from nx import with_checksum  # noqa: E402
from nxc import transpile  # noqa: E402


def sh(cmd, **kw):
    print("+", " ".join(cmd))
    subprocess.run(cmd, check=True, **kw)


def build_nxs():
    for name, extra in (("int_nxs", []),
                        ("int_nxs_native", ["-march=native"])):
        text = open(os.path.join(HERE, "bench_speed_mod.nxs")).read()
        text = text.strip()
        body = text.rsplit("#", 1)[0] if "#" in text else text
        c = transpile(with_checksum(body), runs=REPS)
        cpath = os.path.join(BIN, name + ".c")
        open(cpath, "w").write(c)
        sh(["gcc", "-O3", "-fwrapv", *extra, "-o",
            os.path.join(BIN, name), cpath, "-lm"])


def build_blood():
    d = os.path.join(BIN, "_blood_int_blood")
    os.makedirs(d, exist_ok=True)
    shutil.copy(os.path.join(HERE, "main.blood"),
                os.path.join(d, "main.blood"))
    shutil.copy(os.path.join(HERE, "package.blood"),
                os.path.join(d, "package.blood"))
    sh([BLOOD, "build", "--release", "nxbench.main", "-o",
        os.path.join(BIN, "int_blood")], cwd=d)


if __name__ == "__main__":
    os.makedirs(BIN, exist_ok=True)
    build_nxs()
    build_blood()
    print("built into", BIN)
