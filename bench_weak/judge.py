"""Mechanical judges for the weak-model bench.

Each judge returns (status, detail) where status is one of:
  ok, compile_error, runtime_error, wrong_result, timeout
Blood is judged in two stages (blood check, then blood run) so compile
and runtime failures stay separate. NX-S sources are expected WITHOUT
the trailing checksum; the harness appends it with nx.with_checksum,
exactly like the preserved corpus in bench_tokens/.
"""
import os
import subprocess
import sys
import tempfile

TOOLS = os.path.expanduser("~/workspace/cha-x-pl-revival/tools")
sys.path.insert(0, TOOLS)

from nx import with_checksum  # noqa: E402
from nxstack import compile_nxs_package  # noqa: E402
from chax_pl_vm import ChaXReferenceVm, ChaXVmTrap  # noqa: E402

REG = os.path.expanduser("~/workspace/cha-x-pl-revival/spec/chax_web_registry.json")
BLOOD = os.path.expanduser("~/workspace/blood-test/blood-0.0.25/blood")
TIMEOUT = 60

PACKAGE_BLOOD = """Package {
    name: "bench"
    version: "0.1.0"
    entry: "bench.main"
}
"""


def judge_python(code: str, expected: str):
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "main.py")
        with open(path, "w") as f:
            f.write(code)
        try:
            r = subprocess.run([sys.executable, path], capture_output=True,
                               text=True, timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            return "timeout", ""
        if r.returncode != 0:
            err = (r.stderr or "").strip().splitlines()
            last = err[-1] if err else ""
            if "SyntaxError" in r.stderr or "IndentationError" in r.stderr:
                return "compile_error", last
            return "runtime_error", last
        lines = [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]
        got = lines[-1] if lines else ""
        return ("ok", got) if got == expected else ("wrong_result", got)


def judge_nxs(code: str, expected: str):
    src = code.strip()
    try:
        pkg = compile_nxs_package(with_checksum(src), registry_path=REG)
    except Exception as e:  # NxError and friends
        return "compile_error", str(e)[:200]
    try:
        # Step budget matches the deployed JS runtime default (200,000);
        # the reference VM's own default of 10,000 is a host parameter.
        result = ChaXReferenceVm(max_steps=200000).execute_package_bytes(pkg)
    except ChaXVmTrap as e:
        return "runtime_error", str(e)[:200]
    except Exception as e:
        return "runtime_error", str(e)[:200]
    val = result.return_value
    got = val if isinstance(val, str) else str(val)
    return ("ok", got) if got == expected else ("wrong_result", got)


def judge_blood(code: str, expected: str):
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, "package.blood"), "w") as f:
            f.write(PACKAGE_BLOOD)
        with open(os.path.join(d, "main.blood"), "w") as f:
            f.write(code)
        try:
            c = subprocess.run([BLOOD, "check"], cwd=d, capture_output=True,
                               text=True, timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            return "timeout", "check"
        if c.returncode != 0:
            detail = ((c.stdout or "") + (c.stderr or "")).strip().splitlines()
            return "compile_error", (detail[0] if detail else "")[:200]
        try:
            r = subprocess.run([BLOOD, "run"], cwd=d, capture_output=True,
                               text=True, timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            return "timeout", "run"
        if r.returncode != 0:
            detail = ((r.stdout or "") + (r.stderr or "")).strip().splitlines()
            return "runtime_error", (detail[0] if detail else "")[:200]
        lines = [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]
        got = lines[-1] if lines else ""
        return ("ok", got) if got == expected else ("wrong_result", got)


JUDGES = {"python": judge_python, "nxs": judge_nxs, "blood": judge_blood}
