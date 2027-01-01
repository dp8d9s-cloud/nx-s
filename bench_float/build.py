#!/usr/bin/env python3
"""Build both sides of the float bench into bench_float/bin/.

NX-S side: tools/nxc.py transpiles src/float.nxs to C (in-process
--runs mode: fn0 is called REPS times, arena reset between calls).
Compiled with gcc -O3 -fwrapv (the documented C AOT convention;
see bench_text/README.md). A -march=native variant is built as a
secondary data point.

Blood side: blood build --release (Blood 0.0.25's standard
release mode), entry bloodfloat.main, REPS internal repetitions
accumulating the per-rep sum.

Per-rep result on both sides: sum_{i=1}^{200000} sqrt(double(i))
= 59628702.799 (NX-S fstr rendering; the double itself is
bit-identical across implementations because the summation order
and IEEE operations are identical).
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
REPS = 400

sys.path.insert(0, TOOLS)
from nx import with_checksum  # noqa: E402
from nxc import transpile  # noqa: E402


def sh(cmd, **kw):
    print("+", " ".join(cmd))
    subprocess.run(cmd, check=True, **kw)


def build_nxs():
    for name, runs, extra in (
        ("float_nxs", REPS, []),
        ("float_nxs_native", REPS, ["-march=native"]),
        ("verify_float_nxs", 1, []),
    ):
        text = open(os.path.join(SRC, "float.nxs")).read().strip()
        body = text.rsplit("#", 1)[0]  # drop any stored checksum
        c = transpile(with_checksum(body), runs=runs)
        cpath = os.path.join(BIN, name + ".c")
        open(cpath, "w").write(c)
        sh(["gcc", "-O3", "-fwrapv", *extra, "-o",
            os.path.join(BIN, name), cpath, "-lm"])


def build_blood():
    for pkg_src, entry, out_name in (
        ("main.blood", "bloodfloat.main", "float_blood"),
        ("verify_main.blood", "bloodfloatverify.main",
         "verify_float_blood"),
    ):
        pkg = "package.blood" if out_name == "float_blood" \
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
