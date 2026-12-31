"""Build the NX web demo program (single NX-S program, in-language routing).

Segments use symbolic labels (j@name / ?@name); this script resolves them
to item indices, writes demo.nxs (checksummed source) and demo.cxp1
(compiled package), and prints the source for inspection.
"""
import re
from pathlib import Path

from nx import with_checksum
from nxstack import compile_nxs_package

HERE = Path(__file__).resolve().parent
REG = HERE.parent / "spec" / "chax_web_registry.json"

SEGMENTS = [
    ("start", [
        "7", "1", "cap0", "val", ">0",
        "<0", '"path"', "mget", ">1",
        "<1", '"/"', "xeq", "?@home",
        "<1", '"/bench"', "xeq", "?@bench",
        "<1", '"/data"', "xeq", "?@data",
        "<1", '"/fact"', "xeq", "?@fact",
        "404", ">4",
        '"<h1>404 not found</h1>"', ">3",
        "j@end",
    ]),
    ("home", [
        "200", ">4",
        "<0", '"query"', "mget", ">1",
        "<1", '"name"', "has", "?@named",
        '"guest"', ">2",
        "j@gotname",
    ]),
    ("named", [
        "<1", '"name"', "mget", ">2",
    ]),
    ("gotname", [
        "<2", "esc", ">2",
        '"<h1>NX Web Demo</h1><p>Hello, "', "<2", "cat",
        '"!</p><p>Routes: / /bench /data /fact - try ?name=</p>"', "cat", ">3",
        "j@end",
    ]),
    ("bench", [
        "200", ">4",
        '"<h1>Bench results</h1><p>Tokens (cl100k, 16 programs): '
        'NX-S 373 / Python 454 / NX v0 658</p>'
        '<p>Success: 16/16 in all formats</p>"', ">3",
        "j@end",
    ]),
    ("data", [
        "200", ">4",
        "lst", "5", "psh", "4", "psh", "3", "psh", "2", "psh", "1", "psh",
        '"+"', "join", ">5",
        '"<p>"', "<5", "cat", '" = 15</p>"', "cat", ">3",
        "j@end",
    ]),
    ("fact", [
        "200", ">4",
        "5", "cl1.1", "str", "txt", ">5",
        '"<p>5! = "', "<5", "cat", '"</p>"', "cat", ">3",
    ]),
    ("end", [
        "map", '"status"', "<4", "set", '"body"', "<3", "set", "ret",
    ]),
    # function 1: factorial (section-local jump targets stay literal)
    ("fn1", [
        "fn1.1",
        "dup", "2", "lt", "?10",
        "dup", "1", "-", "cl1.1", "*", "j10",
        ">2", "<2", "ret",
    ]),
]


def build() -> str:
    labels: dict[str, int] = {}
    items: list[str] = []
    for name, segment in SEGMENTS:
        labels[name] = len(items)
        items.extend(segment)
    resolved = []
    for item in items:
        m = re.fullmatch(r"([j?])@(\w+)", item)
        if m:
            resolved.append(f"{m.group(1)}{labels[m.group(2)]}")
        else:
            resolved.append(item)
    return "s1 " + " ".join(resolved)


if __name__ == "__main__":
    source = with_checksum(build())
    (HERE / "demo.nxs").write_text(source + "\n", encoding="utf-8")
    package = compile_nxs_package(source, registry_path=REG)
    (HERE / "demo.cxp1").write_bytes(package)
    print(source)
    print(f"package: {len(package)} bytes")
