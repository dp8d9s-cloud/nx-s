import os, subprocess, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from nx import with_checksum
from nxstack import compile_nxs_package
from chax_pl_vm import ChaXReferenceVm, ChaXText, ChaXVmTrap

def run(src):
    vm = ChaXReferenceVm(max_steps=10**6)
    return vm.execute_package_bytes(
        compile_nxs_package(with_checksum(src))).return_value

def run_js(src):
    harness = (
        'import { runProgram } from "./nxs.mjs";\n'
        'import { withChecksum } from "./nx_js_helper.mjs";\n')
    # nxs.mjs checksum is internal; use the python-computed source instead
    full = with_checksum(src)
    js = ('import { runProgram } from "./nxs.mjs";\n'
          f'const r = runProgram({full!r});\n'
          'console.log(typeof r === "object" && r !== null && "s" in r ? r.s : r);\n')
    import tempfile
    tools = os.path.dirname(os.path.abspath(__file__))
    with tempfile.NamedTemporaryFile(
            "w", suffix=".mjs", dir=tools, delete=False) as fh:
        fh.write(js)
        path = fh.name
    try:
        r = subprocess.run(["node", path], capture_output=True,
                           text=True, cwd=tools)
    finally:
        os.unlink(path)
    if r.returncode != 0:
        raise RuntimeError(r.stderr[:300])
    return r.stdout.strip()

class TestJson(unittest.TestCase):
    def test_parse_navigate(self):
        src = ('s1 "{\\"a\\":[10,20,30],\\"b\\":7}" jparse >0 '
               '<0 "a" mget >1 <1 0 get <1 1 get + <1 2 get + ret')
        self.assertEqual(run(src), 60)
    def test_parse_types(self):
        self.assertEqual(run('s1 "3.5" jparse fstr ret'), "3.5")
        self.assertEqual(run('s1 "true" jparse ret'), 1)
        self.assertEqual(run('s1 "null" jparse ret'), 0)
        self.assertEqual(run('s1 "\\"hi\\"" jparse ret'), "hi")
    def test_stringify(self):
        src = ('s1 map >0 <0 "k" 42 set "s" "v" set jstr ret')
        self.assertEqual(run(src), '{"k":42,"s":"v"}')
        self.assertEqual(run('s1 lst 1 psh 2.5 psh "x" psh jstr ret'),
                         '[1,2.5,"x"]')
    def test_roundtrip(self):
        src = 's1 "{\\"n\\":1,\\"t\\":[true,null]}" jparse jstr ret'
        self.assertEqual(run(src), '{"n":1,"t":[1,0]}')
    def test_traps(self):
        for src in ('s1 "{bad" jparse ret', 's1 "1e999" jparse ret'):
            with self.assertRaises(ChaXVmTrap, msg=src):
                run(src)
    def test_js_parity(self):
        self.assertEqual(run_js('s1 "{\\"a\\":[10,20,30]}" jparse >0 '
                                '<0 "a" mget >1 <1 0 get <1 1 get + '
                                '<1 2 get + ret'), "60")
        self.assertEqual(run_js('s1 map >0 <0 "k" 42 set jstr ret'),
                         '{"k":42}')
        self.assertEqual(run_js('s1 1.5 2.25 f+ fstr ret'), "3.75")

if __name__ == "__main__":
    unittest.main()
