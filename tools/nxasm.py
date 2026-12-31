"""nxasm — label assembler for NX-S.

Canonical NX-S uses numeric jump targets. Numbers are cheap for the
machine and brittle for the author: insert one item and every target
after it is wrong. AI authors should write labels; this assembler
resolves them, per function section, into the canonical numeric form.

Text mode:  assemble("1 @loop dup 1 - dup 0 eq ?@done j@loop @done ret")
            -> "1 dup 1 - dup 0 eq ?6 j1 ret" (indices are section-local)
List mode:  assemble_items([...]) does the same for item lists
            (used by programmatic builders).

Input text has no "s1" prefix and no checksum; add both afterwards
(nx.with_checksum wraps the assembled output).
"""
from __future__ import annotations

import re

from nx import with_checksum
from nxstack import _items

_LABEL_DEF = re.compile(r"@(\w+)")
_LABEL_REF = re.compile(r"(j|\?|try)@(\w+)")
_FN_HEADER = re.compile(r"fn\d+\.\d+")
_USE = re.compile(r"use:([a-z][a-z0-9_]*(?:,[a-z][a-z0-9_]*)*)")
_NAMED_CALL = re.compile(r"cl@([a-z][a-z0-9_]*)\.(\d+)")


def assemble_items(lines):
    """Resolve @labels in one function's item list (header excluded)."""
    labels, items = {}, []
    for ln in lines:
        if ln.startswith("@"):
            labels[ln[1:]] = len(items)
        else:
            items.append(ln)
    out = []
    for it in items:
        m = _LABEL_REF.fullmatch(it)
        if m:
            name = m.group(2)
            if name not in labels:
                raise ValueError(f"nxasm: undefined label @{name}")
            out.append(f"{m.group(1)}{labels[name]}")
        elif it.startswith("sw{"):
            def _sub(mm):
                name = mm.group(1)
                if name not in labels:
                    raise ValueError(f"nxasm: undefined label @{name}")
                return str(labels[name])
            out.append(re.sub(r"@(\w+)", _sub, it))
        else:
            out.append(it)
    return out


def assemble(text: str) -> str:
    """Resolve @labels in a whole module's item text (no s1 / checksum).

    Sections split at fn<id>.<argc> headers; label indices are local to
    each section, exactly as the compiler counts them.
    """
    tokens = _items(with_checksum("s1 " + text))
    if tokens and tokens[0] == "s1":
        tokens = tokens[1:]
    # Import directives (v2.13): `use:min,max` pulls stdlib sections in;
    # `cl@min.2` calls by name. Directives are stripped before label
    # resolution so item indices are unaffected.
    used: list[str] = []
    kept: list[str] = []
    for tok in tokens:
        m = _USE.fullmatch(tok)
        if m:
            used.extend(m.group(1).split(","))
        else:
            kept.append(tok)
    tokens = kept
    if used:
        from nxstdlib import STDLIB_BY_ID, STDLIB_NAMES
        defined = {int(t[2:].split(".")[0]) for t in tokens
                   if _FN_HEADER.fullmatch(t)}
        for name in used:
            if name not in STDLIB_NAMES:
                raise ValueError(f"nxasm: unknown stdlib name {name!r}")
            fid, _argc = STDLIB_NAMES[name]
            if fid not in defined:
                tokens.extend(STDLIB_BY_ID[fid])
                defined.add(fid)
        rewritten: list[str] = []
        for tok in tokens:
            m = _NAMED_CALL.fullmatch(tok)
            if m:
                name, argc = m.group(1), int(m.group(2))
                if name not in STDLIB_NAMES:
                    raise ValueError(f"nxasm: unknown stdlib name {name!r}")
                fid, want = STDLIB_NAMES[name]
                if argc != want:
                    raise ValueError(
                        f"nxasm: cl@{name} takes {want} args, got {argc}")
                rewritten.append(f"cl{fid}.{argc}")
            else:
                rewritten.append(tok)
        tokens = rewritten
    sections: list[list[str]] = [[]]
    for tok in tokens:
        if _FN_HEADER.fullmatch(tok):
            sections.append([tok])
        else:
            sections[-1].append(tok)
    out: list[str] = []
    for section in sections:
        header = []
        body = section
        if body and _FN_HEADER.fullmatch(body[0]):
            header, body = body[:1], body[1:]
        out.extend(header)
        out.extend(assemble_items(body))
    return " ".join(out)
