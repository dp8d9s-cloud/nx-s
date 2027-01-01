#!/usr/bin/env python3
"""Build both sides of the text bench into bench_text/bin/.

NX-S side: tools/nxc.py transpiles src/text.nxs to C (in-process
--runs mode: fn0 is called REPS times, arena reset between calls,
int results summed and printed). Compiled with gcc -O3 -fwrapv
(the documented C AOT convention; see BENCH_TEXT_20261231.md).
A -march=native variant is built as a secondary data point.

Blood side: blood build --release (Blood 0.0.25's standard
release mode), entry benchtext.main, REPS internal repetitions
accumulating the same total.

Both bench binaries must print TOTAL = REPS * 30000.
"""
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "src")
BIN = os.path.join(HERE, "bin")
TOOLS = os.path.join(HERE, "..", "tools")
BLOOD = os.path.expanduser("~/workspace/blood-test/blood-0.0.25/blood")
REPS = 20000

sys.path.insert(0, TOOLS)
from nx import with_checksum  # noqa: E402
from nxc import transpile  # noqa: E402


def sh(cmd, **kw):
    print("+", " ".join(cmd))
    subprocess.run(cmd, check=True, **kw)


def build_nxs():
    for name, runs, extra in (
        ("text_nxs", REPS, []),
        ("text_nxs_native", REPS, ["-march=native"]),
        ("verify_text_nxs", 1, []),
    ):
        src_name = "text.nxs" if runs > 1 else "verify_text.nxs"
        text = open(os.path.join(SRC, src_name)).read().strip()
        body = text.rsplit("#", 1)[0]  # drop any stored checksum
        c = transpile(with_checksum(body), runs=runs)
        cpath = os.path.join(BIN, name + ".c")
        open(cpath, "w").write(c)
        sh(["gcc", "-O3", "-fwrapv", *extra, "-o",
            os.path.join(BIN, name), cpath, "-lm"])


def build_blood():
    for pkg_src, entry, out_name in (
        ("main.blood", "benchtext.main", "text_blood"),
        ("verify_main.blood", "benchtextverify.main", "verify_text_blood"),
    ):
        pkg = "package.blood" if out_name == "text_blood" \
            else "verify_package.blood"
        d = os.path.join(BIN, "_blood_" + out_name)
        os.makedirs(d, exist_ok=True)
        shutil.copy(os.path.join(SRC, pkg_src), os.path.join(d, pkg_src))
        shutil.copy(os.path.join(SRC, pkg), os.path.join(d, "package.blood"))
        sh([BLOOD, "build", "--release", entry, "-o",
            os.path.join(BIN, out_name)], cwd=d)


if __name__ == "__main__":
    os.makedirs(BIN, exist_ok=True)
    build_nxs()
    build_blood()
    print("built into", BIN)
