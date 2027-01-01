"""NX-S -> C transpiler (AOT native backend), v2 with TEXT + int lists.

Emits one C function per NX-S function from the compiled ProgramIR:
registers become typed local variables, every instruction gets a label,
jumps become goto. gcc/clang -O3 then does register allocation and the
dispatch cost disappears entirely — this is the AOT path past the
interpreter wall.

Register types are recovered by a static inference pass over the IR
(int / text / int-list, propagated through MOV, calls and returns, to a
fixpoint). A register with conflicting types, or an instruction outside
the supported set (maps, capabilities, TEXT_JOIN, TEXT_SPLIT), is
rejected with a clear error: those programs stay on the VM/JS runtimes
where the capability boundary lives.

Semantics matched to the reference VM: signed values, truncating
division/modulo, zero divisors trap, strict TEXT bounds trap, list
bounds trap, 4096-element list cap. Strings are UTF-8; TEXT_LEN /
TEXT_CHAR / TEXT_SLICE count code points, as the VM does.
"""
from __future__ import annotations

import struct
import sys

from nx import NxError
from nxstack import parse_nxs_module

_SUPPORTED = {
    "NOP", "U64_CONST", "MOV", "I64_ADD", "I64_SUB", "I64_MUL", "I64_DIV",
    "I64_MOD", "I64_EQ", "I64_LT", "JMP", "JMP_IF", "CALL", "RET",
    "CHECKPOINT", "TRAP",
    "LOAD_TEXT", "LOAD_CONST",
    "TEXT_CONCAT", "TEXT_LEN", "TEXT_CHAR", "TEXT_SLICE",
    "TEXT_ESCAPE_HTML", "TEXT_EQ", "U64_TO_TOKEN", "TOKEN_TO_TEXT",
    "TEXT_JOIN", "TEXT_SPLIT",
    "TEXT_BUILDER_NEW", "TEXT_BUILDER_ADD", "TEXT_BUILDER_FINISH",
    "TEXT_TO_U64",
    "LIST_NEW", "LIST_PUSH", "LIST_GET", "LIST_LEN", "LIST_SORT",
    "LIST_SET",
    # v2.8
    "I64_NE", "I64_LE", "I64_NOT", "I64_AND", "I64_OR", "I64_XOR",
    "I64_SHL", "I64_SHR", "TEXT_FIND", "LIST_POP", "LIST_REV",
    # v2.9 floats (JSON ops stay VM/JS-only: no map support in C)
    "F64_CONST", "F64_ADD", "F64_SUB", "F64_MUL", "F64_DIV", "F64_LT",
    "F64_EQ", "I64_TO_F64", "F64_TO_I64", "F64_SQRT", "F64_TO_TEXT",
}

_BINOP = {"I64_ADD": "+", "I64_SUB": "-", "I64_MUL": "*"}

# Runtime value tag written by each producing op (0=int, 1=text,
# 2=list). The tag travels through MOV/CALL/RET with the value, so
# main can print any return type without static inference.
_TAG = {}
for _n in ("U64_CONST", "I64_ADD", "I64_SUB", "I64_MUL", "I64_DIV",
           "I64_MOD", "I64_EQ", "I64_LT", "TEXT_LEN", "TEXT_CHAR",
           "TEXT_TO_U64", "TEXT_EQ", "LIST_LEN",
           "I64_NE", "I64_LE", "I64_NOT", "I64_AND", "I64_OR",
           "I64_XOR", "I64_SHL", "I64_SHR", "TEXT_FIND",
           "F64_LT", "F64_EQ", "F64_TO_I64"):
    _TAG[_n] = 0
for _n in ("LOAD_TEXT", "LOAD_CONST", "TEXT_CONCAT", "TEXT_SLICE",
           "TEXT_ESCAPE_HTML", "U64_TO_TOKEN", "F64_TO_TEXT",
           "TEXT_JOIN", "TEXT_BUILDER_FINISH"):
    _TAG[_n] = 1
for _n in ("F64_CONST", "F64_ADD", "F64_SUB", "F64_MUL", "F64_DIV",
           "I64_TO_F64", "F64_SQRT"):
    _TAG[_n] = 3
for _n in ("LIST_NEW", "LIST_SORT", "LIST_REV", "TEXT_SPLIT"):
    _TAG[_n] = 2

_INT, _TEXT, _LIST, _UNK, _BAD = "int", "text", "list", "?", "!"
_BUILDER = "builder"
_FLOAT = "float"
_TAG["TEXT_BUILDER_NEW"] = 4

_C_TYPE = {_INT: "int64_t", _TEXT: "NxStr *", _LIST: "NxList *"}

_PREAMBLE = r"""
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include <time.h>
static void nx_trap(int code) {
    fprintf(stderr, "trap %d\n", code); exit(3);
}
static int nx_depth = 1;  /* call depth, main = 1 (VM parity: >64 traps) */
typedef struct { int64_t len; int64_t cps; const char *data; } NxStr;
typedef struct NxListS NxList;
typedef struct NxBuilderS NxBuilder;
typedef struct { int64_t tag; int64_t i; double f; NxStr *s; NxList *l; NxBuilder *b; } NxVal;
struct NxListS { int64_t len, cap; NxVal *data; };
typedef struct NxSegS { const char *data; int64_t len; int64_t rep; } NxSeg;
typedef struct NxSegBlockS NxSegBlock;
struct NxSegBlockS { NxSegBlock *next; int64_t n; NxSeg segs[512]; };
struct NxBuilderS { int64_t len, cps; NxSegBlock *head, *tail;
                    NxSeg *last; };
static NxStr nx_empty_s = {0, 0, ""};
static int64_t nx_cp_len(const char *d, int64_t len);
static char *nx_arena = NULL;
static int64_t nx_arena_off = 0;
#define NX_ARENA_SIZE (512LL * 1024 * 1024)
static void nx_reset_arena(void) { nx_arena_off = 0; }
static void *nx_alloc(int64_t n) {
    if (n > (1 << 20)) {
        void *p = malloc((size_t)n);
        if (!p) nx_trap(250);
        return p;
    }
    if (!nx_arena) {
        nx_arena = malloc(NX_ARENA_SIZE);
        if (!nx_arena) nx_trap(250);
    }
    int64_t need = (n + 15) & ~15LL;
    if (nx_arena_off + need > NX_ARENA_SIZE) nx_trap(251);
    void *p = nx_arena + nx_arena_off;
    nx_arena_off += need;
    return p;
}
static NxStr *nx_str_new(const char *data, int64_t len) {
    NxStr *s = nx_alloc(sizeof(NxStr));
    char *d = nx_alloc(len);
    if (len) memcpy(d, data, (size_t)len);
    s->len = len; s->cps = nx_cp_len(d, len); s->data = d;
    return s;
}
static int64_t nx_cp_len(const char *d, int64_t len) {
    /* SWAR: code points = bytes - UTF-8 continuation bytes.
       A byte-wise scan here silently dominated every text-length
       and builder-finish measurement. */
    int64_t cont = 0;
    int64_t i = 0;
    /* four independent popcount chains: a single accumulating
       popcount is latency-bound and measured 13us per 30KB */
    uint64_t c0 = 0, c1 = 0, c2 = 0, c3 = 0;
    for (; i + 32 <= len; i += 32) {
        uint64_t w0, w1, w2, w3;
        memcpy(&w0, d + i, 8);
        memcpy(&w1, d + i + 8, 8);
        memcpy(&w2, d + i + 16, 8);
        memcpy(&w3, d + i + 24, 8);
        c0 += __builtin_popcountll((w0 & 0x8080808080808080ULL)
            & ~((w0 & 0x4040404040404040ULL) << 1));
        c1 += __builtin_popcountll((w1 & 0x8080808080808080ULL)
            & ~((w1 & 0x4040404040404040ULL) << 1));
        c2 += __builtin_popcountll((w2 & 0x8080808080808080ULL)
            & ~((w2 & 0x4040404040404040ULL) << 1));
        c3 += __builtin_popcountll((w3 & 0x8080808080808080ULL)
            & ~((w3 & 0x4040404040404040ULL) << 1));
    }
    cont = (int64_t)(c0 + c1 + c2 + c3);
    for (; i + 8 <= len; i += 8) {
        uint64_t w;
        memcpy(&w, d + i, 8);
        uint64_t is_cont = (w & 0x8080808080808080ULL)
            & ~((w & 0x4040404040404040ULL) << 1);
        cont += __builtin_popcountll(is_cont);
    }
    for (; i < len; i++)
        if (((unsigned char)d[i] & 0xC0) == 0x80) cont++;
    return len - cont;
}
static int64_t nx_cp_offset(const char *d, int64_t len, int64_t idx) {
    int64_t n = 0;
    for (int64_t i = 0; i < len; i++) {
        if (((unsigned char)d[i] & 0xC0) != 0x80) {
            if (n == idx) return i;
            n++;
        }
    }
    return len;
}
static NxStr *nx_str_new_cps(const char *data, int64_t len, int64_t cps) {
    NxStr *s = nx_alloc(sizeof(NxStr));
    char *d = nx_alloc(len > 0 ? len : 1);
    if (len) memcpy(d, data, (size_t)len);
    s->len = len; s->cps = cps; s->data = d;
    return s;
}
static NxStr *nx_concat(const NxStr *a, const NxStr *b) {
    NxStr *s = nx_alloc(sizeof(NxStr));
    char *d = nx_alloc(a->len + b->len);
    if (a->len) memcpy(d, a->data, (size_t)a->len);
    if (b->len) memcpy(d + a->len, b->data, (size_t)b->len);
    s->len = a->len + b->len; s->cps = a->cps + b->cps; s->data = d;
    return s;
}
static int64_t nx_text_len(const NxStr *a) { return a->cps; }
static int64_t nx_text_char(const NxStr *a, int64_t idx) {
    if (idx < 0 || idx >= nx_cp_len(a->data, a->len)) nx_trap(0x52);
    int64_t off = nx_cp_offset(a->data, a->len, idx);
    unsigned char c = (unsigned char)a->data[off];
    if (c < 0x80) return c;
    int extra = (c >= 0xF0) ? 3 : (c >= 0xE0) ? 2 : 1;
    int64_t cp = c & (0x7F >> (extra + 1));
    for (int i = 1; i <= extra; i++)
        cp = (cp << 6) | ((unsigned char)a->data[off + i] & 0x3F);
    return cp;
}
static NxStr *nx_text_slice(const NxStr *a, int64_t lo, int64_t hi) {
    int64_t total = nx_cp_len(a->data, a->len);
    if (lo < 0 || hi < lo || hi > total) nx_trap(0x53);
    int64_t o1 = nx_cp_offset(a->data, a->len, lo);
    int64_t o2 = nx_cp_offset(a->data, a->len, hi);
    return nx_str_new(a->data + o1, o2 - o1);
}
static NxStr *nx_escape(const NxStr *a) {
    char *d = nx_alloc(a->len * 6 + 1);
    int64_t w = 0;
    for (int64_t i = 0; i < a->len; i++) {
        const char *rep = NULL; char ch = a->data[i];
        if (ch == '&') rep = "&amp;";
        else if (ch == '<') rep = "&lt;";
        else if (ch == '>') rep = "&gt;";
        else if (ch == '"') rep = "&quot;";
        else if (ch == '\'') rep = "&#39;";
        if (rep) { int64_t L = (int64_t)strlen(rep); memcpy(d + w, rep, (size_t)L); w += L; }
        else d[w++] = ch;
    }
    NxStr *s = nx_alloc(sizeof(NxStr)); s->len = w;
    s->cps = nx_cp_len(d, w); s->data = d;
    return s;
}
static int64_t nx_text_eq(const NxStr *a, const NxStr *b) {
    return a->len == b->len && (a->len == 0 || memcmp(a->data, b->data, (size_t)a->len) == 0);
}
static NxStr *nx_from_int(int64_t v) {
    char buf[32];
    int n = snprintf(buf, sizeof buf, "%lld", (long long)v);
    return nx_str_new(buf, n);
}
static int64_t nx_parse_u64(const NxStr *a) {
    if (a->len < 1 || a->len > 19) nx_trap(0x50);
    int64_t v = 0;
    for (int64_t i = 0; i < a->len; i++) {
        char ch = a->data[i];
        if (ch < '0' || ch > '9') nx_trap(0x50);
        int digit = ch - '0';
        if (v > (INT64_MAX - digit) / 10) nx_trap(0x50);
        v = v * 10 + digit;
    }
    return v;
}
static NxList *nx_list_new(void) {
    NxList *l = nx_alloc(sizeof(NxList));
    l->len = 0; l->cap = 8;
    l->data = malloc(8 * sizeof(NxVal));
    if (!l->data) nx_trap(250);
    return l;
}
static inline void nx_list_push(NxList *l, NxVal v) {
    if (l->len >= 4096) nx_trap(0x41);
    if (l->len == l->cap) {
        l->cap *= 2;
        l->data = realloc(l->data, (size_t)l->cap * sizeof(NxVal));
        if (!l->data) nx_trap(250);
    }
    l->data[l->len++] = v;
}
static inline NxVal nx_list_get(NxList *l, int64_t i) {
    if (i < 0 || i >= l->len) nx_trap(0x42);
    return l->data[i];
}
static inline void nx_list_set(NxList *l, int64_t i, NxVal v) {
    if (i < 0 || i >= l->len) nx_trap(0x71);
    l->data[i] = v;
}
static int nx_cmp(const void *x, const void *y) {
    int64_t a = ((const NxVal *)x)->i, b = ((const NxVal *)y)->i;
    return (a > b) - (a < b);
}
static NxStr *nx_ftoa(double x) {
    if (!isfinite(x)) nx_trap(0x66);
    char buf[512];
    snprintf(buf, sizeof buf, "%.6f", x);
    char *dot = strchr(buf, '.');
    if (dot) {
        char *e = buf + strlen(buf) - 1;
        while (e > dot && *e == '0') *e-- = 0;
        if (e == dot) *e = 0;
    }
    if (strcmp(buf, "-0") == 0) strcpy(buf, "0");
    return nx_str_new(buf, (int64_t)strlen(buf));
}
static int64_t nx_find(const NxStr *a, const NxStr *b) {
    if (b->len == 0) return 0;
    for (int64_t i = 0; i + b->len <= a->len; i++) {
        if (memcmp(a->data + i, b->data, (size_t)b->len) == 0)
            return nx_cp_len(a->data, i);
    }
    return -1;
}
static NxList *nx_list_reversed(NxList *l) {
    NxList *s = nx_list_new();
    for (int64_t i = l->len - 1; i >= 0; i--) nx_list_push(s, l->data[i]);
    return s;
}

/* Segmented builder ("rope"): chunks are immutable, so add only
   records a (data, len) reference in arena blocks of 512 segments
   and finish copies every byte exactly once. The previous design
   (one growing buffer) copied the accumulated payload at every
   doubling, which measured ~10us of a 13us append loop. */
static NxSegBlock *nx_segblock_new(void) {
    NxSegBlock *blk = nx_alloc(sizeof(NxSegBlock));
    blk->next = NULL; blk->n = 0;
    return blk;
}
static NxStr *nx_str_from_segments(NxSegBlock *head, int64_t len,
                                   int64_t cps) {
    if (cps > 32768) nx_trap(0x70);
    NxStr *s = nx_alloc(sizeof(NxStr));
    char *d = nx_alloc(len > 0 ? len : 1);
    int64_t off = 0;
    for (NxSegBlock *blk = head; blk; blk = blk->next) {
        for (int64_t i = 0; i < blk->n; i++) {
            /* inline word copy: a memcpy call per segment measured
               ~4ns, which dominated the finish walk */
            const char *sp = blk->segs[i].data;
            int64_t sn = blk->segs[i].len, j = 0;
            for (; j + 8 <= sn; j += 8) {
                uint64_t w;
                memcpy(&w, sp + j, 8);
                memcpy(d + off + j, &w, 8);
            }
            for (; j < sn; j++) d[off + j] = sp[j];
            /* repeated chunk: fill the rest by exponential
               self-copy (log2(rep) memmoves) */
            int64_t total = sn * blk->segs[i].rep, copied = sn;
            while (copied < total) {
                int64_t step = copied < total - copied
                    ? copied : total - copied;
                memmove(d + off + copied, d + off, (size_t)step);
                copied += step;
            }
            off += total;
        }
    }
    s->len = len; s->cps = cps; s->data = d;
    return s;
}
static NxBuilder *nx_builder_new(void) {
    NxBuilder *b = nx_alloc(sizeof(NxBuilder));
    b->len = 0; b->cps = 0;
    b->head = b->tail = nx_segblock_new();
    b->last = NULL;
    return b;
}
static inline void nx_builder_add(NxBuilder *b, const NxStr *chunk) {
    if (b->len + chunk->len > 1048576) nx_trap(0x6F);
    if (chunk->len) {
        /* b->last caches &tail->segs[tail->n - 1] (NULL when empty);
           segments are only ever mutated through this function and
           finish only reads them, so the cache cannot go stale */
        NxSeg *last = b->last;
        if (last && last->data == chunk->data
                && last->len == chunk->len) {
            last->rep++;
        } else if (last && last->rep == 1
                && last->data + last->len == chunk->data) {
            last->len += chunk->len;
        } else {
            if (b->tail->n == 512) {
                b->tail->next = nx_segblock_new();
                b->tail = b->tail->next;
            }
            last = &b->tail->segs[b->tail->n];
            last->data = chunk->data;
            last->len = chunk->len;
            last->rep = 1;
            b->tail->n++;
            b->last = last;
        }
        b->len += chunk->len;
        b->cps += chunk->cps;
    }
}
static NxStr *nx_builder_finish(NxBuilder *b) {
    return nx_str_from_segments(b->head, b->len, b->cps);
}
static NxStr *nx_join(NxList *l, const NxStr *sep) {
    int64_t total = 0, cps = 0;
    for (int64_t i = 0; i < l->len; i++) {
        if (l->data[i].tag != 1) nx_trap(0x49);
        total += l->data[i].s->len + (i ? sep->len : 0);
        cps += l->data[i].s->cps + (i ? sep->cps : 0);
    }
    if (cps > 32768) nx_trap(0x49);
    NxStr *s = nx_alloc(sizeof(NxStr));
    char *d = nx_alloc(total > 0 ? total : 1);
    int64_t off = 0;
    for (int64_t i = 0; i < l->len; i++) {
        if (i && sep->len) { memcpy(d + off, sep->data, (size_t)sep->len); off += sep->len; }
        if (l->data[i].s->len) { memcpy(d + off, l->data[i].s->data, (size_t)l->data[i].s->len); off += l->data[i].s->len; }
    }
    s->len = total; s->cps = cps; s->data = d;
    return s;
}
static NxList *nx_split(const NxStr *a, const NxStr *sep) {
    if (sep->len == 0) nx_trap(0x55);
    NxList *l = nx_list_new();
    int64_t start = 0;
    for (;;) {
        int64_t hit = -1;
        for (int64_t i = start; i + sep->len <= a->len; i++) {
            if (memcmp(a->data + i, sep->data, (size_t)sep->len) == 0) { hit = i; break; }
        }
        int64_t end = (hit < 0) ? a->len : hit;
        NxStr *part = nx_alloc(sizeof(NxStr));
        int64_t plen = end - start;
        char *d = nx_alloc(plen > 0 ? plen : 1);
        if (plen) memcpy(d, a->data + start, (size_t)plen);
        part->len = plen; part->data = d;
        NxVal v = {0}; v.tag = 1; v.s = part;
        nx_list_push(l, v);
        if (hit < 0) break;
        start = hit + sep->len;
    }
    return l;
}
static NxList *nx_list_sorted(NxList *l) {
    NxList *s = nx_list_new();
    for (int64_t i = 0; i < l->len; i++) nx_list_push(s, l->data[i]);
    qsort(s->data, (size_t)s->len, sizeof(NxVal), nx_cmp);
    return s;
}
""".strip()


def _merge(old, new):
    if old in (None, _UNK):
        return new
    if new in (None, _UNK) or old == new:
        return old
    return _BAD


_INT_OPS = {
    "NOP", "CHECKPOINT", "U64_CONST", "MOV", "TRAP", "JMP", "JMP_IF",
    "CALL", "RET", "I64_ADD", "I64_SUB", "I64_MUL", "I64_DIV",
    "I64_MOD", "I64_EQ", "I64_LT", "I64_NE", "I64_LE", "I64_NOT",
    "I64_AND", "I64_OR", "I64_XOR", "I64_SHL", "I64_SHR",
}


def _unboxed_candidates(sections, raw_types, raw_rets):
    """Functions that can be emitted as raw int64_t code: every
    register they WRITE is provably int (unwritten registers read as
    the VM's int 0), the return is provably int, only int-subset ops
    are used, and every callee is itself a candidate (closure)."""
    cand = set()
    for fid, argc, ir in sections:
        if raw_rets.get(fid) != _INT:
            continue
        if any(ins.name not in _INT_OPS for ins in ir.instructions):
            continue
        ok = True
        for ins in ir.instructions:
            if ins.name in ("JMP", "JMP_IF", "RET", "TRAP", "NOP",
                            "CHECKPOINT"):
                continue
            dst = ins.operands[0]
            if raw_types[fid][dst] != _INT:
                ok = False
                break
        if ok:
            cand.add(fid)
    changed = True
    while changed:
        changed = False
        for fid, argc, ir in sections:
            if fid not in cand:
                continue
            for ins in ir.instructions:
                if ins.name == "CALL" and ins.operands[1] not in cand:
                    cand.discard(fid)
                    changed = True
                    break
    return cand


def _sign_analysis(ir, argc):
    """Per-instruction register sign states (True = provably >= 0).

    Monotone dataflow over the instruction graph: a register is
    non-negative at a point only if every reaching write proves it.
    Unwritten registers start at the VM's 0 (non-negative); function
    arguments are unknown. Used to pick the unsigned (fast) form of
    division/modulo, whose results are identical when both operands
    are non-negative.
    """
    n = len(ir.instructions)
    nregs = ir.register_count
    succ = [[] for _ in range(n)]
    for pc, ins in enumerate(ir.instructions):
        if ins.name == "JMP":
            succ[pc] = [ins.operands[0]]
        elif ins.name == "JMP_IF":
            succ[pc] = [ins.operands[1], pc + 1]
        elif ins.name in ("RET", "TRAP"):
            succ[pc] = []
        else:
            succ[pc] = [pc + 1] if pc + 1 < n else []
    entry = [True] * nregs
    for i in range(min(argc, nregs)):
        entry[i] = False

    def transfer(state, ins):
        out = list(state)
        name, op = ins.name, ins.operands
        if name in ("JMP", "JMP_IF", "RET", "TRAP", "NOP", "CHECKPOINT"):
            return out
        d = op[0]
        if name == "U64_CONST":
            out[d] = op[1] < (1 << 63)
        elif name == "MOV":
            out[d] = state[op[1]]
        elif name in ("I64_ADD", "I64_MUL"):
            out[d] = state[op[1]] and state[op[2]]
        elif name in ("I64_DIV", "I64_MOD"):
            out[d] = state[op[1]] and state[op[2]]
        elif name in ("I64_EQ", "I64_LT", "I64_NE", "I64_LE", "I64_NOT"):
            out[d] = True
        elif name == "I64_AND":
            out[d] = state[op[1]] or state[op[2]]
        elif name in ("I64_OR", "I64_XOR"):
            out[d] = state[op[1]] and state[op[2]]
        elif name == "I64_SHR":
            out[d] = state[op[1]]
        else:  # I64_SUB, I64_SHL, CALL, anything else
            out[d] = False
        return out

    states = [None] * n
    states[0] = entry
    work = [0]
    while work:
        pc = work.pop()
        if states[pc] is None:
            continue
        out = transfer(states[pc], ir.instructions[pc])
        for s in succ[pc]:
            if s >= n:
                continue
            if states[s] is None:
                states[s] = out
                work.append(s)
            else:
                merged = [a and b for a, b in zip(states[s], out)]
                if merged != states[s]:
                    states[s] = merged
                    work.append(s)
    return states


def _fsign_analysis(ir, argc, signs):
    """Per-instruction float sign states (True = the register's
    float value is provably NOT < 0, i.e. >= 0 or NaN).

    Sound basis for eliding the F64_SQRT domain check: the check
    traps exactly when the operand is < 0, so where the operand is
    provably not < 0 the check can never fire, and sqrt() receives
    the identical value either way (NaN propagates identically,
    -0.0 is not < 0 and sqrt(-0.0) is -0.0). Monotone AND-merge
    dataflow mirroring _sign_analysis. A register is "not < 0"
    after a write only when the write proves it:
      - F64_CONST whose value is not < 0 (NaN and -0.0 included)
      - I64_TO_F64 of a provably non-negative int (int signs)
      - F64_SQRT (a trapping input produces no output at all;
        every value that flows out is >= 0 or NaN)
      - F64_ADD / F64_MUL / F64_DIV of two not-<0 operands
        (results are >= 0, +-0, +inf or NaN — never < 0; the
        F64_DIV zero-divisor trap fires before any output)
      - MOV (copies the state)
    Everything else — F64_SUB, CALL, loads, arguments, unwritten
    registers — is unknown (False).
    """
    n = len(ir.instructions)
    nregs = ir.register_count
    succ = [[] for _ in range(n)]
    for pc, ins in enumerate(ir.instructions):
        if ins.name == "JMP":
            succ[pc] = [ins.operands[0]]
        elif ins.name == "JMP_IF":
            succ[pc] = [ins.operands[1], pc + 1]
        elif ins.name in ("RET", "TRAP"):
            succ[pc] = []
        else:
            succ[pc] = [pc + 1] if pc + 1 < n else []
    entry = [False] * nregs

    def transfer(pc, state, ins):
        out = list(state)
        name, op = ins.name, ins.operands
        if name in ("JMP", "JMP_IF", "RET", "TRAP", "NOP", "CHECKPOINT"):
            return out
        d = op[0]
        if name == "MOV":
            out[d] = state[op[1]]
        elif name == "F64_CONST":
            value = struct.unpack("<d", struct.pack("<Q", op[1]))[0]
            out[d] = not (value < 0)
        elif name == "I64_TO_F64":
            out[d] = bool(signs[pc] and signs[pc][op[1]])
        elif name == "F64_SQRT":
            out[d] = True
        elif name in ("F64_ADD", "F64_MUL", "F64_DIV"):
            out[d] = state[op[1]] and state[op[2]]
        else:
            out[d] = False
        return out

    states = [None] * n
    if n:
        states[0] = entry
    work = [0] if n else []
    while work:
        pc = work.pop()
        if states[pc] is None:
            continue
        out = transfer(pc, states[pc], ir.instructions[pc])
        for s in succ[pc]:
            if s >= n:
                continue
            if states[s] is None:
                states[s] = out
                work.append(s)
            else:
                merged = [a and b for a, b in zip(states[s], out)]
                if merged != states[s]:
                    states[s] = merged
                    work.append(s)
    return states


def _emit_function_int(fid, argc, ir) -> list:
    """Unboxed int64_t emission for a proven all-int function, plus
    its boxed NxVal wrapper for mixed callers."""
    signs = _sign_analysis(ir, argc)
    params = ", ".join(f"int64_t a{i}" for i in range(argc)) or "void"
    lines = [f"static int64_t fn{fid}_i({params}) {{"]
    decls = []
    for reg in range(ir.register_count):
        init = f"a{reg}" if reg < argc else "0"
        decls.append(f"int64_t r{reg} = {init};")
    lines.append("    " + " ".join(decls))
    for pc, ins in enumerate(ir.instructions):
        name, op = ins.name, ins.operands
        lines.append(f"L{pc}:;")
        if name in ("NOP", "CHECKPOINT"):
            pass
        elif name == "U64_CONST":
            lines.append(f"    r{op[0]} = (int64_t){op[1]}ULL;")
        elif name == "MOV":
            lines.append(f"    r{op[0]} = r{op[1]};")
        elif name in _BINOP:
            lines.append(f"    r{op[0]} = r{op[1]} {_BINOP[name]} r{op[2]};")
        elif name == "I64_DIV":
            if signs[pc] and signs[pc][op[1]] and signs[pc][op[2]]:
                lines.append(
                    f"    if (r{op[2]} == 0) nx_trap(13);"
                    f" r{op[0]} = (int64_t)((uint64_t)r{op[1]}"
                    f" / (uint64_t)r{op[2]});")
            else:
                lines.append(
                    f"    if (r{op[2]} == 0) nx_trap(13);"
                    f" r{op[0]} = r{op[1]} / r{op[2]};")
        elif name == "I64_MOD":
            if signs[pc] and signs[pc][op[1]] and signs[pc][op[2]]:
                lines.append(
                    f"    if (r{op[2]} == 0) nx_trap(24);"
                    f" r{op[0]} = (int64_t)((uint64_t)r{op[1]}"
                    f" % (uint64_t)r{op[2]});")
            else:
                lines.append(
                    f"    if (r{op[2]} == 0) nx_trap(24);"
                    f" r{op[0]} = r{op[1]} % r{op[2]};")
        elif name == "I64_EQ":
            lines.append(f"    r{op[0]} = (r{op[1]} == r{op[2]});")
        elif name == "I64_LT":
            lines.append(f"    r{op[0]} = (r{op[1]} < r{op[2]});")
        elif name == "I64_NE":
            lines.append(f"    r{op[0]} = (r{op[1]} != r{op[2]});")
        elif name == "I64_LE":
            lines.append(f"    r{op[0]} = (r{op[1]} <= r{op[2]});")
        elif name == "I64_NOT":
            lines.append(f"    r{op[0]} = !r{op[1]};")
        elif name == "I64_AND":
            lines.append(f"    r{op[0]} = r{op[1]} & r{op[2]};")
        elif name == "I64_OR":
            lines.append(f"    r{op[0]} = r{op[1]} | r{op[2]};")
        elif name == "I64_XOR":
            lines.append(f"    r{op[0]} = r{op[1]} ^ r{op[2]};")
        elif name in ("I64_SHL", "I64_SHR"):
            sym = "<<" if name == "I64_SHL" else ">>"
            lines.append(
                f"    if (r{op[2]} < 0 || r{op[2]} > 63) nx_trap(0x1F);"
                f" r{op[0]} = r{op[1]} {sym} r{op[2]};")
        elif name == "JMP":
            lines.append(f"    goto L{op[0]};")
        elif name == "JMP_IF":
            lines.append(f"    if (r{op[0]}) goto L{op[1]};")
        elif name == "CALL":
            dst, func, base, cnt = op
            args = ", ".join(f"r{base + i}" for i in range(cnt))
            lines.append("    if (++nx_depth > 64) nx_trap(252);")
            lines.append(f"    r{dst} = fn{func}_i({args});")
            lines.append("    nx_depth--;")
        elif name == "RET":
            lines.append(f"    return r{op[0]};")
        elif name == "TRAP":
            lines.append(f"    nx_trap({op[0]});")
    lines.append("    nx_trap(255);")
    lines.append("}")
    bparams = ", ".join(f"NxVal a{i}" for i in range(argc)) or "void"
    call_args = ", ".join(f"a{i}.i" for i in range(argc))
    lines.append(f"static NxVal fn{fid}({bparams}) {{")
    lines.append(f"    NxVal res = {{0}}; res.i = fn{fid}_i({call_args});"
                 " res.tag = 0; return res;")
    lines.append("}")
    return lines


def _infer(sections, default=True):
    """Return ({fid: [register types]}, {fid: return type})."""
    types = {}
    rets = {}
    meta = {}
    for fid, argc, ir in sections:
        types[fid] = [_UNK] * ir.register_count
        rets[fid] = _UNK
        meta[fid] = (argc, ir)

    def set_t(fid, reg, t):
        old = types[fid][reg]
        new = _merge(old, t)
        if new != old:
            types[fid][reg] = new
            return True
        return False

    changed = True
    rounds = 0
    while changed and rounds < 60:
        changed = False
        rounds += 1
        for fid, argc, ir in sections:
            tt = types[fid]
            for ins in ir.instructions:
                name, op = ins.name, ins.operands
                if name == "U64_CONST":
                    changed |= set_t(fid, op[0], _INT)
                elif name in ("LOAD_TEXT", "LOAD_CONST"):
                    changed |= set_t(fid, op[0], _TEXT)
                elif name == "MOV":
                    changed |= set_t(fid, op[0], tt[op[1]])
                elif name in ("I64_ADD", "I64_SUB", "I64_MUL", "I64_DIV",
                              "I64_MOD", "I64_EQ", "I64_LT", "TEXT_LEN",
                              "TEXT_CHAR", "TEXT_TO_U64", "TEXT_EQ",
                              "LIST_GET", "LIST_LEN"):
                    changed |= set_t(fid, op[0], _INT)
                elif name in ("TEXT_CONCAT", "TEXT_SLICE",
                              "TEXT_ESCAPE_HTML", "U64_TO_TOKEN",
                              "TOKEN_TO_TEXT", "TEXT_JOIN"):
                    changed |= set_t(fid, op[0], _TEXT)
                elif name in ("LIST_NEW", "LIST_SORT", "TEXT_SPLIT"):
                    changed |= set_t(fid, op[0], _LIST)
                elif name == "TEXT_BUILDER_NEW":
                    changed |= set_t(fid, op[0], _BUILDER)
                elif name == "TEXT_BUILDER_FINISH":
                    changed |= set_t(fid, op[0], _TEXT)
                elif name in ("F64_CONST", "F64_ADD", "F64_SUB",
                              "F64_MUL", "F64_DIV", "F64_SQRT",
                              "I64_TO_F64"):
                    changed |= set_t(fid, op[0], _FLOAT)
                elif name in ("F64_TO_I64", "F64_LT", "F64_EQ"):
                    changed |= set_t(fid, op[0], _INT)
                elif name == "F64_TO_TEXT":
                    changed |= set_t(fid, op[0], _TEXT)
                elif name == "CALL":
                    dst, callee, base, cnt = op
                    changed |= set_t(fid, dst, rets.get(callee, _UNK))
                    if callee in meta:
                        for i in range(cnt):
                            changed |= set_t(callee, i, tt[base + i])
                elif name == "RET":
                    merged = _merge(rets[fid], tt[op[0]])
                    if merged != rets[fid]:
                        rets[fid] = merged
                        changed = True
    if default:
        for fid, tt in types.items():
            for i, t in enumerate(tt):
                if t in (_UNK, _BAD):
                    tt[i] = _INT
        for fid in rets:
            if rets[fid] in (_UNK, _BAD):
                rets[fid] = _INT
    return types, rets


def _pool_decls(pool):
    lines = []
    for i, value in enumerate(pool):
        if not isinstance(value, str):
            raise NxError(-1, "pool", "string constants for the C backend",
                          repr(value), ("use the VM/JS runtime",))
        raw = value.encode("utf-8")
        esc = "".join(f"\\x{b:02x}" for b in raw)
        lines.append(f'static const char pool_bytes_{i}[] = "{esc}";')
        lines.append(f"static NxStr pool_str_{i} = "
                     f"{{ {len(raw)}, {len(value)}, pool_bytes_{i} }};")
    return lines


_NUMERIC_OPS = _INT_OPS | {
    "F64_CONST", "F64_ADD", "F64_SUB", "F64_MUL", "F64_DIV",
    "F64_LT", "F64_EQ", "I64_TO_F64", "F64_TO_I64", "F64_SQRT",
}


def _pure_numeric(sections, raw_types, raw_rets):
    """Functions whose values are only int/float: no tag-sensitive
    operation exists inside them, so per-op runtime tag writes can
    be elided (the tag is set once, statically, at each RET)."""
    cand = set()
    for fid, argc, ir in sections:
        if raw_rets.get(fid) not in (_INT, _FLOAT, _UNK):
            continue
        if any(ins.name not in _NUMERIC_OPS for ins in ir.instructions):
            continue
        if any(t not in (_INT, _FLOAT, _UNK) for t in raw_types[fid]):
            continue
        cand.add(fid)
    changed = True
    while changed:
        changed = False
        for fid, argc, ir in sections:
            if fid not in cand:
                continue
            for ins in ir.instructions:
                if ins.name == "CALL" and ins.operands[1] not in cand:
                    cand.discard(fid)
                    changed = True
                    break
    return cand


def _emit_function(fid, argc, ir, types, rets, pure=False, raw_types=None) -> list:
    signs = _sign_analysis(ir, argc)
    fsigns = _fsign_analysis(ir, argc, signs)
    params = ", ".join(f"NxVal a{i}" for i in range(argc)) or "void"
    lines = [f"static NxVal fn{fid}({params}) {{"]
    decls = []
    for reg in range(ir.register_count):
        init = f"a{reg}" if reg < argc else "{0}"
        decls.append(f"NxVal r{reg} = {init};")
    lines.append("    " + " ".join(decls))
    for pc, ins in enumerate(ir.instructions):
        name, op = ins.name, ins.operands
        if name not in _SUPPORTED:
            raise NxError(pc, name, "supported instruction for C backend",
                          name, ("run this program on the VM/JS runtime",))
        lines.append(f"L{pc}:;")
        if name in ("NOP", "CHECKPOINT"):
            pass
        elif name == "U64_CONST":
            lines.append(f"    r{op[0]}.i = (int64_t){op[1]}ULL;")
        elif name in ("LOAD_TEXT", "LOAD_CONST"):
            lines.append(f"    r{op[0]}.s = &pool_str_{op[1]};")
        elif name in ("MOV", "TOKEN_TO_TEXT"):
            lines.append(f"    r{op[0]} = r{op[1]};")
        elif name in _BINOP:
            lines.append(
                f"    r{op[0]}.i = r{op[1]}.i {_BINOP[name]} r{op[2]}.i;")
        elif name == "I64_DIV":
            lines.append(
                f"    if (r{op[2]}.i == 0) nx_trap(13);"
                f" r{op[0]}.i = r{op[1]}.i / r{op[2]}.i;")
        elif name == "I64_MOD":
            lines.append(
                f"    if (r{op[2]}.i == 0) nx_trap(24);"
                f" r{op[0]}.i = r{op[1]}.i % r{op[2]}.i;")
        elif name == "I64_EQ":
            lines.append(f"    r{op[0]}.i = (r{op[1]}.i == r{op[2]}.i);")
        elif name == "I64_LT":
            lines.append(f"    r{op[0]}.i = (r{op[1]}.i < r{op[2]}.i);")
        elif name == "TEXT_CONCAT":
            lines.append(
                f"    r{op[0]}.s = nx_concat(r{op[1]}.s, r{op[2]}.s);")
        elif name == "TEXT_BUILDER_NEW":
            lines.append(f"    r{op[0]}.b = nx_builder_new();")
        elif name == "TEXT_BUILDER_ADD":
            lines.append(
                f"    nx_builder_add(r{op[0]}.b, r{op[1]}.s);")
        elif name == "TEXT_BUILDER_FINISH":
            lines.append(
                f"    r{op[0]}.s = nx_builder_finish(r{op[1]}.b);")
        elif name == "TEXT_JOIN":
            lines.append(
                f"    r{op[0]}.s = nx_join(r{op[1]}.l, r{op[2]}.s);")
        elif name == "TEXT_SPLIT":
            lines.append(
                f"    r{op[0]}.l = nx_split(r{op[1]}.s, r{op[2]}.s);")
        elif name == "TEXT_LEN":
            lines.append(f"    r{op[0]}.i = nx_text_len(r{op[1]}.s);")
        elif name == "TEXT_CHAR":
            lines.append(
                f"    r{op[0]}.i = nx_text_char(r{op[1]}.s, r{op[2]}.i);")
        elif name == "TEXT_SLICE":
            lines.append(
                f"    r{op[0]}.s = nx_text_slice(r{op[1]}.s, r{op[2]}.i,"
                f" r{op[3]}.i);")
        elif name == "TEXT_ESCAPE_HTML":
            lines.append(f"    r{op[0]}.s = nx_escape(r{op[1]}.s);")
        elif name == "TEXT_EQ":
            lines.append(
                f"    r{op[0]}.i = nx_text_eq(r{op[1]}.s, r{op[2]}.s);")
        elif name == "U64_TO_TOKEN":
            lines.append(f"    r{op[0]}.s = nx_from_int(r{op[1]}.i);")
        elif name == "TEXT_TO_U64":
            lines.append(f"    r{op[0]}.i = nx_parse_u64(r{op[1]}.s);")
        elif name == "LIST_NEW":
            lines.append(f"    r{op[0]}.l = nx_list_new();")
        elif name == "LIST_PUSH":
            lines.append(
                f"    nx_list_push(r{op[0]}.l, r{op[1]});")
        elif name == "LIST_SET":
            lines.append(
                f"    nx_list_set(r{op[0]}.l, r{op[1]}.i, r{op[2]});")
        elif name == "LIST_GET":
            lines.append(
                f"    r{op[0]} = nx_list_get(r{op[1]}.l, r{op[2]}.i);")
        elif name == "LIST_LEN":
            lines.append(f"    r{op[0]}.i = r{op[1]}.l->len;")
        elif name == "LIST_SORT":
            lines.append(f"    r{op[0]}.l = nx_list_sorted(r{op[1]}.l);")
        elif name == "I64_NE":
            lines.append(f"    r{op[0]}.i = (r{op[1]}.i != r{op[2]}.i);")
        elif name == "I64_LE":
            lines.append(f"    r{op[0]}.i = (r{op[1]}.i <= r{op[2]}.i);")
        elif name == "I64_NOT":
            lines.append(f"    r{op[0]}.i = !r{op[1]}.i;")
        elif name == "I64_AND":
            lines.append(f"    r{op[0]}.i = r{op[1]}.i & r{op[2]}.i;")
        elif name == "I64_OR":
            lines.append(f"    r{op[0]}.i = r{op[1]}.i | r{op[2]}.i;")
        elif name == "I64_XOR":
            lines.append(f"    r{op[0]}.i = r{op[1]}.i ^ r{op[2]}.i;")
        elif name in ("I64_SHL", "I64_SHR"):
            sym = "<<" if name == "I64_SHL" else ">>"
            lines.append(
                f"    if (r{op[2]}.i < 0 || r{op[2]}.i > 63) nx_trap(0x1F);"
                f" r{op[0]}.i = r{op[1]}.i {sym} r{op[2]}.i;")
        elif name == "F64_CONST":
            value = struct.unpack("<d", struct.pack("<Q", op[1]))[0]
            lines.append(f"    r{op[0]}.f = {value!r};")
        elif name in ("F64_ADD", "F64_SUB", "F64_MUL", "F64_DIV"):
            sym = {"F64_ADD": "+", "F64_SUB": "-",
                   "F64_MUL": "*", "F64_DIV": "/"}[name]
            if name == "F64_DIV":
                lines.append(
                    f"    if (r{op[2]}.f == 0.0) nx_trap(0x60);"
                    f" r{op[0]}.f = r{op[1]}.f / r{op[2]}.f;")
            else:
                lines.append(
                    f"    r{op[0]}.f = r{op[1]}.f {sym} r{op[2]}.f;")
        elif name == "F64_LT":
            lines.append(f"    r{op[0]}.i = (r{op[1]}.f < r{op[2]}.f);")
        elif name == "F64_EQ":
            lines.append(f"    r{op[0]}.i = (r{op[1]}.f == r{op[2]}.f);")
        elif name == "I64_TO_F64":
            lines.append(f"    r{op[0]}.f = (double)r{op[1]}.i;")
        elif name == "F64_TO_I64":
            lines.append(
                f"    if (!isfinite(r{op[1]}.f) ||"
                f" r{op[1]}.f >= 9223372036854775808.0 ||"
                f" r{op[1]}.f <= -9223372036854775809.0) nx_trap(0x64);"
                f" r{op[0]}.i = (int64_t)r{op[1]}.f;")
        elif name == "F64_SQRT":
            if fsigns[pc] and fsigns[pc][op[1]]:
                lines.append(f"    r{op[0]}.f = sqrt(r{op[1]}.f);")
            else:
                lines.append(
                    f"    if (r{op[1]}.f < 0) nx_trap(0x65);"
                    f" r{op[0]}.f = sqrt(r{op[1]}.f);")
        elif name == "F64_TO_TEXT":
            lines.append(f"    r{op[0]}.s = nx_ftoa(r{op[1]}.f);")
        elif name == "TEXT_FIND":
            lines.append(
                f"    r{op[0]}.i = nx_find(r{op[1]}.s, r{op[2]}.s);")
        elif name == "LIST_POP":
            lines.append(
                f"    if (r{op[1]}.l->len == 0) nx_trap(0x57);"
                f" r{op[0]} = r{op[1]}.l->data[--r{op[1]}.l->len];")
        elif name == "LIST_REV":
            lines.append(
                f"    r{op[0]}.l = nx_list_reversed(r{op[1]}.l);")
        elif name == "JMP":
            lines.append(f"    goto L{op[0]};")
        elif name == "JMP_IF":
            lines.append(f"    if (r{op[0]}.i) goto L{op[1]};")
        elif name == "CALL":
            dst, func, base, cnt = op
            args = ", ".join(f"r{base + i}" for i in range(cnt))
            lines.append("    if (++nx_depth > 64) nx_trap(252);")
            lines.append(f"    r{dst} = fn{func}({args});")
            lines.append("    nx_depth--;")
        elif name == "RET":
            if pure:
                tag = 3 if (raw_types and raw_types[fid][op[0]] == _FLOAT) else 0
                lines.append(f"    r{op[0]}.tag = {tag}; return r{op[0]};")
            else:
                lines.append(f"    return r{op[0]};")
        elif name == "TRAP":
            lines.append(f"    nx_trap({op[0]});")
        if name in _TAG and not pure:
            lines[-1] += f" r{op[0]}.tag = {_TAG[name]};"
    lines.append("    nx_trap(255);")
    lines.append("}")
    return lines


def _dispatch_print(var):
    return (
        f'    if ({var}.tag == 3) {{\n'
        f'        NxStr *fs = nx_ftoa({var}.f);\n'
        '        fwrite(fs->data, 1, (size_t)fs->len, stdout);\n'
        '        printf("\\n");\n'
        f'    }} else if ({var}.tag == 4) {{\n'
        f'        NxStr *bs = nx_builder_finish({var}.b);\n'
        '        fwrite(bs->data, 1, (size_t)bs->len, stdout);\n'
        '        printf("\\n");\n'
        f'    }} else if ({var}.tag == 1) {{\n'
        f'        fwrite({var}.s->data, 1, (size_t){var}.s->len, stdout);\n'
        '        printf("\\n");\n'
        f'    }} else if ({var}.tag == 2) {{\n'
        f'        for (int64_t i = 0; i < {var}.l->len; i++)\n'
        '            printf("%s%lld", i ? "," : "",\n'
        f'                   (long long){var}.l->data[i].i);\n'
        '        printf("\\n");\n'
        '    } else {\n'
        f'        printf("%lld\\n", (long long){var}.i);\n'
        '    }')


def _print_stmt(ret_t):
    return '    NxVal res = fn0();\n' + _dispatch_print("res")


# ---------------------------------------------------------------------
# Typed-register codegen: functions whose registers carry ONE static
# type at every program point (per-pc type dataflow; stack slots may
# change type between points and are split into one C variable per
# (register, type) pair) are emitted with raw C values instead of the
# boxed NxVal register machine. A boxed wrapper keeps the uniform
# fnN(NxVal...) ABI for mixed callers. Candidacy is fail-closed: any
# BAD merge, unsupported opcode, operand-kind mismatch, fluid named
# register, or typed-callee signature mismatch keeps the boxed path.
# ---------------------------------------------------------------------

_CTYPE = {_INT: "int64_t", _FLOAT: "double", _TEXT: "NxStr *",
          _LIST: "NxList *", _BUILDER: "NxBuilder *", _UNK: "int64_t"}
_CFIELD = {_INT: "i", _FLOAT: "f", _TEXT: "s", _LIST: "l",
           _BUILDER: "b", _UNK: "i"}
_CTAG = {_INT: 0, _FLOAT: 3, _TEXT: 1, _LIST: 2, _BUILDER: 4, _UNK: 0}

_TYPED_OPS = {
    "NOP", "CHECKPOINT", "U64_CONST", "F64_CONST", "LOAD_TEXT",
    "LOAD_CONST", "MOV", "TRAP", "JMP", "JMP_IF", "CALL", "RET",
    "I64_ADD", "I64_SUB", "I64_MUL", "I64_DIV", "I64_MOD", "I64_EQ",
    "I64_LT", "I64_NE", "I64_LE", "I64_NOT", "I64_AND", "I64_OR",
    "I64_XOR", "I64_SHL", "I64_SHR",
    "F64_ADD", "F64_SUB", "F64_MUL", "F64_DIV", "F64_LT", "F64_EQ",
    "I64_TO_F64", "F64_TO_I64", "F64_SQRT", "F64_TO_TEXT",
    "TEXT_CONCAT", "TEXT_LEN", "TEXT_CHAR", "TEXT_SLICE",
    "TEXT_ESCAPE_HTML", "TEXT_EQ", "TEXT_FIND", "TEXT_JOIN",
    "TEXT_SPLIT", "U64_TO_TOKEN", "TOKEN_TO_TEXT", "TEXT_TO_U64",
    "LIST_NEW", "LIST_PUSH", "LIST_GET", "LIST_LEN", "LIST_POP",
    "LIST_SORT", "LIST_REV", "LIST_SET",
    "TEXT_BUILDER_NEW", "TEXT_BUILDER_ADD", "TEXT_BUILDER_FINISH",
}

_RESULT_KIND = {}
for _n in ("U64_CONST", "I64_ADD", "I64_SUB", "I64_MUL", "I64_DIV",
           "I64_MOD", "I64_EQ", "I64_LT", "I64_NE", "I64_LE",
           "I64_NOT", "I64_AND", "I64_OR", "I64_XOR", "I64_SHL",
           "I64_SHR", "TEXT_LEN", "TEXT_CHAR", "TEXT_EQ",
           "TEXT_FIND", "TEXT_TO_U64", "LIST_GET", "LIST_LEN",
           "LIST_POP", "F64_TO_I64", "F64_LT", "F64_EQ"):
    _RESULT_KIND[_n] = _INT
for _n in ("F64_CONST", "F64_ADD", "F64_SUB", "F64_MUL", "F64_DIV",
           "F64_SQRT", "I64_TO_F64"):
    _RESULT_KIND[_n] = _FLOAT
for _n in ("LOAD_TEXT", "LOAD_CONST", "TEXT_CONCAT", "TEXT_SLICE",
           "TEXT_ESCAPE_HTML", "U64_TO_TOKEN", "TOKEN_TO_TEXT",
           "TEXT_JOIN", "F64_TO_TEXT", "TEXT_BUILDER_FINISH"):
    _RESULT_KIND[_n] = _TEXT
for _n in ("LIST_NEW", "LIST_SORT", "LIST_REV", "TEXT_SPLIT"):
    _RESULT_KIND[_n] = _LIST
_RESULT_KIND["TEXT_BUILDER_NEW"] = _BUILDER


def _pc_types(fid, argc, ir, param_kinds, ret_kinds, raw_rets):
    """Per-pc register types: (states, after_states) or None if any
    merge conflicts (BAD). states[pc] is the type vector BEFORE the
    instruction at pc. param_kinds gives the entry types of the
    argument registers; ret_kinds/raw_rets type CALL results."""
    n = len(ir.instructions)
    nregs = ir.register_count
    succ = [[] for _ in range(n)]
    for pc, ins in enumerate(ir.instructions):
        if ins.name == "JMP":
            succ[pc] = [ins.operands[0]]
        elif ins.name == "JMP_IF":
            succ[pc] = [ins.operands[1], pc + 1]
        elif ins.name in ("RET", "TRAP"):
            succ[pc] = []
        else:
            succ[pc] = [pc + 1] if pc + 1 < n else []

    def transfer(state, ins, estate):
        out = list(state)
        eout = list(estate)
        name, op = ins.name, ins.operands
        if name == "MOV":
            out[op[0]] = state[op[1]]
            eout[op[0]] = estate[op[1]]
        elif name == "CALL":
            kind = ret_kinds.get(op[1])
            if kind is None:
                kind = raw_rets.get(op[1], _UNK)
            out[op[0]] = kind
            eout[op[0]] = _UNK
        elif name == "TEXT_SPLIT":
            out[op[0]] = _LIST
            eout[op[0]] = _TEXT
        elif name == "LIST_NEW":
            out[op[0]] = _LIST
            eout[op[0]] = _UNK
        elif name in ("LIST_SORT", "LIST_REV"):
            out[op[0]] = _LIST
            eout[op[0]] = estate[op[1]]
        elif name == "LIST_PUSH":
            eout[op[0]] = _merge(estate[op[0]], state[op[1]])
        elif name == "LIST_SET":
            eout[op[0]] = _merge(estate[op[0]], state[op[2]])
        elif name in ("LIST_GET", "LIST_POP"):
            elem = estate[op[1]]
            out[op[0]] = elem if elem not in (_UNK, _BAD) else _BAD
        elif name in _RESULT_KIND:
            out[op[0]] = _RESULT_KIND[name]
            eout[op[0]] = _UNK
        return out, eout

    entry = [_UNK] * nregs
    for i in range(min(argc, nregs)):
        entry[i] = param_kinds.get(i, _UNK)
    states = [None] * n
    estates = [None] * n
    states[0] = entry
    estates[0] = [_UNK] * nregs
    work = [0]
    while work:
        pc = work.pop()
        if states[pc] is None:
            continue
        out, eout = transfer(states[pc], ir.instructions[pc],
                             estates[pc])
        for s in succ[pc]:
            if s >= n:
                continue
            if states[s] is None:
                states[s] = out
                estates[s] = eout
                work.append(s)
            else:
                merged = [_merge(a, b) for a, b in zip(states[s], out)]
                emerged = [_merge(a, b)
                           for a, b in zip(estates[s], eout)]
                if merged != states[s] or emerged != estates[s]:
                    states[s] = merged
                    estates[s] = emerged
                    work.append(s)
    if any(st is None or _BAD in st for st in states):
        return None
    after = []
    for pc in range(n):
        out, _e = transfer(states[pc], ir.instructions[pc],
                           estates[pc])
        after.append(out)
    if any(_BAD in st for st in after):
        return None
    return states, after


def _k(tt, reg, *kinds):
    return tt[reg] == _UNK or tt[reg] in kinds


def _typed_op_ok(ins, tt):
    """Source-operand kind check against the BEFORE state at a pc.
    (Destination kinds are the after-state's by construction; named
    registers are checked separately for type constancy.)"""
    name, op = ins.name, ins.operands
    I, F, T, L, B = _INT, _FLOAT, _TEXT, _LIST, _BUILDER
    if name in ("U64_CONST", "F64_CONST", "LOAD_TEXT", "LOAD_CONST",
                "MOV", "JMP", "RET", "TRAP", "NOP", "CHECKPOINT",
                "CALL", "LIST_NEW", "TEXT_BUILDER_NEW"):
        return True
    if name in ("I64_ADD", "I64_SUB", "I64_MUL", "I64_DIV", "I64_MOD",
                "I64_EQ", "I64_LT", "I64_NE", "I64_LE", "I64_AND",
                "I64_OR", "I64_XOR", "I64_SHL", "I64_SHR"):
        return _k(tt, op[1], I) and _k(tt, op[2], I)
    if name == "I64_NOT":
        return _k(tt, op[1], I)
    if name in ("F64_ADD", "F64_SUB", "F64_MUL", "F64_DIV",
                "F64_LT", "F64_EQ"):
        return _k(tt, op[1], F) and _k(tt, op[2], F)
    if name == "I64_TO_F64":
        return _k(tt, op[1], I)
    if name in ("F64_TO_I64", "F64_SQRT", "F64_TO_TEXT"):
        return _k(tt, op[1], F)
    if name == "TEXT_CONCAT":
        return _k(tt, op[1], T) and _k(tt, op[2], T)
    if name == "TEXT_LEN":
        return _k(tt, op[1], T)
    if name == "TEXT_CHAR":
        return _k(tt, op[1], T) and _k(tt, op[2], I)
    if name == "TEXT_SLICE":
        return (_k(tt, op[1], T) and _k(tt, op[2], I)
                and _k(tt, op[3], I))
    if name == "TEXT_ESCAPE_HTML":
        return _k(tt, op[1], T)
    if name in ("TEXT_EQ", "TEXT_FIND"):
        return _k(tt, op[1], T) and _k(tt, op[2], T)
    if name == "TEXT_JOIN":
        return _k(tt, op[1], L) and _k(tt, op[2], T)
    if name == "TEXT_SPLIT":
        return _k(tt, op[1], T) and _k(tt, op[2], T)
    if name == "U64_TO_TOKEN":
        return _k(tt, op[1], I)
    if name == "TOKEN_TO_TEXT":
        return _k(tt, op[1], T)
    if name == "TEXT_TO_U64":
        return _k(tt, op[1], T)
    if name == "LIST_PUSH":
        return _k(tt, op[0], L)
    if name == "LIST_SET":
        return _k(tt, op[0], L) and _k(tt, op[1], I)
    if name == "LIST_GET":
        return _k(tt, op[1], L) and _k(tt, op[2], I)
    if name == "LIST_LEN":
        return _k(tt, op[1], L)
    if name == "LIST_POP":
        return _k(tt, op[1], L)
    if name in ("LIST_SORT", "LIST_REV"):
        return _k(tt, op[1], L)
    if name == "TEXT_BUILDER_ADD":
        return _k(tt, op[0], B) and _k(tt, op[1], T)
    if name == "TEXT_BUILDER_FINISH":
        return _k(tt, op[1], B)
    if name == "JMP_IF":
        return _k(tt, op[0], I)
    return False


def _typed_candidates(sections, raw_types, raw_rets):
    """fid -> (named register types, per-pc states, after-states,
    return kind). Derived from the per-pc dataflow, iterated so CALL
    result kinds and parameter kinds settle."""
    argc_of = {fid: argc for fid, argc, _ in sections}
    ret_kinds = {}
    param_kinds = {fid: {} for fid, _, _ in sections}
    result = {}
    for _round in range(8):
        result = {}
        new_ret = {}
        new_param = {fid: {} for fid, _, _ in sections}
        for fid, argc, ir in sections:
            if any(ins.name not in _TYPED_OPS
                   for ins in ir.instructions):
                continue
            got = _pc_types(fid, argc, ir, param_kinds[fid],
                            ret_kinds, raw_rets)
            if got is None:
                continue
            states, after = got
            named = {}
            ok = True
            for reg in range(min(16, ir.register_count)):
                kinds = set()
                for pc in range(len(states)):
                    kinds.add(states[pc][reg])
                    kinds.add(after[pc][reg])
                kinds.discard(_UNK)
                if len(kinds) > 1:
                    ok = False
                    break
                named[reg] = kinds.pop() if kinds else _INT
            if not ok:
                continue
            rk = set()
            for pc, ins in enumerate(ir.instructions):
                if not _typed_op_ok(ins, states[pc]):
                    ok = False
                    break
                if ins.name == "RET":
                    rk.add(states[pc][ins.operands[0]])
            if not ok:
                continue
            rk.discard(_UNK)
            if len(rk) > 1:
                continue
            ret = rk.pop() if rk else _INT
            new_ret[fid] = ret
            new_param[fid] = {i: named[i] for i in range(argc)}
            result[fid] = (named, states, after, ret)
        if new_ret == ret_kinds and new_param == param_kinds:
            break
        ret_kinds, param_kinds = new_ret, new_param
    # closure: typed callees must receive matching argument kinds
    changed = True
    while changed:
        changed = False
        for fid, argc, ir in sections:
            if fid not in result:
                continue
            named, states, after, ret = result[fid]
            for pc, ins in enumerate(ir.instructions):
                if ins.name != "CALL":
                    continue
                dst, callee, base, cnt = ins.operands
                if callee not in result:
                    continue
                cnamed = result[callee][0]
                if any(states[pc][base + i] not in (cnamed[i], _UNK)
                       or (states[pc][base + i] == _UNK
                           and cnamed[i] != _INT)
                       for i in range(cnt)):
                    result.pop(fid)
                    changed = True
                    break
    return result


def _ins_reads(ins):
    name, op = ins.name, ins.operands
    if name == "MOV":
        return (op[1],)
    if name in ("JMP_IF", "RET"):
        return (op[0],)
    if name in ("I64_ADD", "I64_SUB", "I64_MUL", "I64_DIV", "I64_MOD",
                "I64_EQ", "I64_LT", "I64_NE", "I64_LE", "I64_AND",
                "I64_OR", "I64_XOR", "I64_SHL", "I64_SHR",
                "F64_ADD", "F64_SUB", "F64_MUL", "F64_DIV",
                "F64_LT", "F64_EQ", "TEXT_CONCAT", "TEXT_EQ",
                "TEXT_FIND", "TEXT_JOIN", "TEXT_SPLIT",
                "LIST_PUSH", "TEXT_BUILDER_ADD"):
        return (op[1], op[2]) if name not in (
            "LIST_PUSH", "TEXT_BUILDER_ADD") else (op[0], op[1])
    if name in ("I64_NOT", "I64_TO_F64", "F64_TO_I64", "F64_SQRT",
                "F64_TO_TEXT", "TEXT_LEN", "TEXT_ESCAPE_HTML",
                "U64_TO_TOKEN", "TOKEN_TO_TEXT", "TEXT_TO_U64",
                "LIST_LEN", "LIST_POP", "LIST_SORT", "LIST_REV",
                "TEXT_BUILDER_FINISH"):
        return (op[1],)
    if name == "TEXT_CHAR":
        return (op[1], op[2])
    if name == "TEXT_SLICE":
        return (op[1], op[2], op[3])
    if name == "LIST_GET":
        return (op[1], op[2])
    if name == "CALL":
        return tuple(op[2] + i for i in range(op[3]))
    return ()


def _ins_write(ins):
    name, op = ins.name, ins.operands
    if name in ("JMP", "JMP_IF", "RET", "TRAP", "NOP", "CHECKPOINT",
                "LIST_PUSH", "TEXT_BUILDER_ADD"):
        return None
    return op[0]


def _reaching_defs(ir):
    """defs_in[pc][reg] = pc of the instruction whose write reaches
    this read point, -1 for the function entry, -2 when several
    definitions merge (no forwarding through those)."""
    n = len(ir.instructions)
    nregs = ir.register_count
    succ = [[] for _ in range(n)]
    for pc, ins in enumerate(ir.instructions):
        if ins.name == "JMP":
            succ[pc] = [ins.operands[0]]
        elif ins.name == "JMP_IF":
            succ[pc] = [ins.operands[1], pc + 1]
        elif ins.name in ("RET", "TRAP"):
            succ[pc] = []
        else:
            succ[pc] = [pc + 1] if pc + 1 < n else []
    defs_in = [None] * n
    defs_in[0] = [-1] * nregs
    work = [0]
    while work:
        pc = work.pop()
        if defs_in[pc] is None:
            continue
        out = list(defs_in[pc])
        w = _ins_write(ir.instructions[pc])
        if w is not None:
            out[w] = pc
        for s in succ[pc]:
            if s >= n:
                continue
            if defs_in[s] is None:
                defs_in[s] = out
                work.append(s)
            else:
                merged = [a if a == b else -2
                          for a, b in zip(defs_in[s], out)]
                if merged != defs_in[s]:
                    defs_in[s] = merged
                    work.append(s)
    return defs_in



def _builder_holds(ir):
    """Forward dataflow: for each pc, which TEXT_BUILDER_NEW sites
    each register may hold on entry. Returns (hold_in, escaped):
    escaped is the set of NEW pcs whose builder leaves the function
    (call argument, list element, return value) or whose identity
    merges with another builder."""
    n = len(ir.instructions)
    nregs = ir.register_count
    succ = [[] for _ in range(n)]
    for pc, ins in enumerate(ir.instructions):
        if ins.name == "JMP":
            succ[pc] = [ins.operands[0]]
        elif ins.name == "JMP_IF":
            succ[pc] = [ins.operands[1], pc + 1]
        elif ins.name in ("RET", "TRAP"):
            succ[pc] = []
        else:
            succ[pc] = [pc + 1] if pc + 1 < n else []
    empty = frozenset()
    hold = [None] * n
    hold[0] = [empty] * nregs
    escaped = set()
    work = [0]
    while work:
        pc = work.pop()
        if hold[pc] is None:
            continue
        before = hold[pc]
        ins = ir.instructions[pc]
        out = list(before)
        if ins.name == "TEXT_BUILDER_NEW":
            out[ins.operands[0]] = frozenset((pc,))
        elif ins.name == "MOV":
            out[ins.operands[0]] = before[ins.operands[1]]
        else:
            w = _ins_write(ins)
            if w is not None:
                out[w] = empty
        if ins.name == "CALL":
            base, cnt = ins.operands[2], ins.operands[3]
            for r in range(base, base + cnt):
                escaped |= before[r]
        elif ins.name == "RET":
            escaped |= before[ins.operands[0]]
        elif ins.name == "LIST_PUSH":
            escaped |= before[ins.operands[1]]
        for s in succ[pc]:
            if s >= n:
                continue
            if hold[s] is None:
                hold[s] = out
                work.append(s)
            else:
                merged = [a | b for a, b in zip(hold[s], out)]
                if merged != hold[s]:
                    hold[s] = merged
                    work.append(s)
    # a builder whose register may hold two different NEW sites at
    # any use cannot be promoted either
    for pc, ins in enumerate(ir.instructions):
        if hold[pc] is None:
            continue
        for reg_set in hold[pc]:
            if len(reg_set) > 1:
                escaped |= reg_set
    return hold, escaped



def _emit_function_typed(fid, argc, ir, named, states, after, ret_t,
                         cand, raw_types):
    tt = named
    signs = _sign_analysis(ir, argc)
    fsigns = _fsign_analysis(ir, argc, signs)
    lines = []
    params = ", ".join(f"{_CTYPE[tt[i]]} a{i}" for i in range(argc)) or "void"
    lines.append(f"static {_CTYPE[ret_t]} fn{fid}_t({params}) {{")

    # --- copy forwarding over reaching definitions -----------------
    defs_in = _reaching_defs(ir)
    jump_targets = set()
    for _ins in ir.instructions:
        if _ins.name == "JMP":
            jump_targets.add(_ins.operands[0])
        elif _ins.name == "JMP_IF":
            jump_targets.add(_ins.operands[1])
    home = {}        # def pc -> C variable its value lives in
    elided_movs = set()

    def _var_of(pc_, reg, kind):
        if reg < 16:
            return f"r{reg}"
        return f"v{reg}_{_INT if kind == _UNK else kind}"

    def _def_var(dpc):
        if dpc in home:
            return home[dpc]
        wreg = _ins_write(ir.instructions[dpc])
        return _var_of(dpc, wreg, after[dpc][wreg])

    def resolve(pc_, reg, seen=frozenset()):
        d = defs_in[pc_][reg] if defs_in[pc_] else -2
        if d >= 0 and (d, reg) not in seen:
            dins = ir.instructions[d]
            if dins.name == "MOV":
                return resolve(d, dins.operands[1], seen | {(d, reg)})
            return _def_var(d)
        if d >= 0:
            return _def_var(d)
        return _var_of(pc_, reg, states[pc_][reg])

    def ultimate_def(pc_, reg, seen=frozenset()):
        d = defs_in[pc_][reg] if defs_in[pc_] else -2
        if d >= 0 and (d, reg) not in seen:
            dins = ir.instructions[d]
            if dins.name == "MOV":
                return ultimate_def(d, dins.operands[1],
                                    seen | {(d, reg)})
        return d

    # reads that hit a merged definition (-2) pin every MOV writing
    # that register (its home variable is read directly somewhere)
    merge_read_regs = set()
    ult_count = {}
    for pc_, ins in enumerate(ir.instructions):
        for reg in _ins_reads(ins):
            if defs_in[pc_] and defs_in[pc_][reg] == -2:
                merge_read_regs.add(reg)
            u = ultimate_def(pc_, reg)
            if u >= 0:
                ult_count[u] = ult_count.get(u, 0) + 1
    # coalescing: a non-MOV def whose only read is the MOV right
    # after it writes the MOV's destination variable instead
    for pc_, ins in enumerate(ir.instructions):
        if ins.name != "MOV" or pc_ in jump_targets or pc_ == 0:
            continue
        src_reg = ins.operands[1]
        if not defs_in[pc_] or defs_in[pc_][src_reg] != pc_ - 1:
            continue
        partner = ir.instructions[pc_ - 1]
        if partner.name == "MOV" or _ins_write(partner) != src_reg:
            continue
        if ult_count.get(pc_ - 1, 0) != 1:
            continue
        dst_var = _var_of(pc_, ins.operands[0],
                          after[pc_][ins.operands[0]])
        if dst_var == _def_var(pc_ - 1):
            continue
        home[pc_ - 1] = dst_var
        elided_movs.add(pc_)
    # dead MOVs: every read forwards through them and no merged read
    # pins their destination register
    for pc_, ins in enumerate(ir.instructions):
        if ins.name == "MOV" and pc_ not in elided_movs:
            if ins.operands[0] not in merge_read_regs:
                elided_movs.add(pc_)

    # --- builder stack promotion (escape analysis) ----------------
    hold_in, escaped_new = _builder_holds(ir)
    promoted_new = {
        pc_ for pc_, ins in enumerate(ir.instructions)
        if ins.name == "TEXT_BUILDER_NEW" and pc_ not in escaped_new}

    def promo_of(pc_, reg):
        s = hold_in[pc_][reg] if hold_in[pc_] else frozenset()
        if len(s) == 1:
            k = next(iter(s))
            if k in promoted_new:
                return k
        return None

    def var(pc, reg, write=False):
        if write:
            if pc in home:
                return home[pc]
            kind = after[pc][reg]
            if reg < 16:
                return f"r{reg}"
            return f"v{reg}_{_INT if kind == _UNK else kind}"
        return resolve(pc, reg)

    declared = set()
    for reg in range(16, ir.register_count):
        for pc in range(len(ir.instructions)):
            for vec in (states[pc], after[pc]):
                kind = vec[reg]
                if kind != _BAD:
                    declared.add((reg, _INT if kind == _UNK else kind))
    for reg in range(min(16, ir.register_count)):
        init = ("0" if tt[reg] in (_INT, _UNK)
                else "0.0" if tt[reg] == _FLOAT else "NULL")
        lines.append(f"    {_CTYPE[tt[reg]]} r{reg} = {init};")
    for reg, kind in sorted(declared):
        init = ("0" if kind == _INT else "0.0" if kind == _FLOAT
                else "NULL")
        lines.append(f"    {_CTYPE[kind]} v{reg}_{kind} = {init};")
    for i in range(argc):
        lines.append(f"    r{i} = a{i};")
    for pc, ins in enumerate(ir.instructions):
        name, op = ins.name, ins.operands
        lines.append(f"L{pc}:;")
        R = lambda reg: var(pc, reg)          # noqa: E731
        W = lambda reg: var(pc, reg, True)    # noqa: E731
        if name in ("NOP", "CHECKPOINT"):
            pass
        elif name == "U64_CONST":
            lines.append(f"    {W(op[0])} = (int64_t){op[1]}ULL;")
        elif name == "F64_CONST":
            value = struct.unpack("<d", struct.pack("<Q", op[1]))[0]
            lines.append(f"    {W(op[0])} = {value!r};")
        elif name in ("LOAD_TEXT", "LOAD_CONST"):
            lines.append(f"    {W(op[0])} = &pool_str_{op[1]};")
        elif name == "MOV":
            if (states[pc][op[1]] == _BUILDER
                    and promo_of(pc, op[1]) is not None):
                pass  # both registers denote the same promoted builder
            elif pc not in elided_movs:
                lines.append(f"    {W(op[0])} = {R(op[1])};")
        elif name in ("I64_ADD", "I64_SUB", "I64_MUL", "I64_AND",
                      "I64_OR", "I64_XOR"):
            sym = {"I64_ADD": "+", "I64_SUB": "-", "I64_MUL": "*",
                   "I64_AND": "&", "I64_OR": "|", "I64_XOR": "^"}[name]
            lines.append(f"    {W(op[0])} = {R(op[1])} {sym} {R(op[2])};")
        elif name in ("I64_DIV", "I64_MOD"):
            code = 13 if name == "I64_DIV" else 24
            sym = "/" if name == "I64_DIV" else "%"
            if signs[pc] and signs[pc][op[1]] and signs[pc][op[2]]:
                lines.append(
                    f"    if ({R(op[2])} == 0) nx_trap({code});"
                    f" {W(op[0])} = (int64_t)((uint64_t){R(op[1])}"
                    f" {sym} (uint64_t){R(op[2])});")
            else:
                lines.append(
                    f"    if ({R(op[2])} == 0) nx_trap({code});"
                    f" {W(op[0])} = {R(op[1])} {sym} {R(op[2])};")
        elif name == "I64_EQ":
            lines.append(f"    {W(op[0])} = ({R(op[1])} == {R(op[2])});")
        elif name == "I64_LT":
            lines.append(f"    {W(op[0])} = ({R(op[1])} < {R(op[2])});")
        elif name == "I64_NE":
            lines.append(f"    {W(op[0])} = ({R(op[1])} != {R(op[2])});")
        elif name == "I64_LE":
            lines.append(f"    {W(op[0])} = ({R(op[1])} <= {R(op[2])});")
        elif name == "I64_NOT":
            lines.append(f"    {W(op[0])} = !{R(op[1])};")
        elif name in ("I64_SHL", "I64_SHR"):
            sym = "<<" if name == "I64_SHL" else ">>"
            lines.append(
                f"    if ({R(op[2])} < 0 || {R(op[2])} > 63)"
                f" nx_trap(0x1F);"
                f" {W(op[0])} = {R(op[1])} {sym} {R(op[2])};")
        elif name in ("F64_ADD", "F64_SUB", "F64_MUL", "F64_DIV"):
            sym = {"F64_ADD": "+", "F64_SUB": "-",
                   "F64_MUL": "*", "F64_DIV": "/"}[name]
            if name == "F64_DIV":
                lines.append(
                    f"    if ({R(op[2])} == 0.0) nx_trap(0x60);"
                    f" {W(op[0])} = {R(op[1])} / {R(op[2])};")
            else:
                lines.append(
                    f"    {W(op[0])} = {R(op[1])} {sym} {R(op[2])};")
        elif name == "F64_LT":
            lines.append(f"    {W(op[0])} = ({R(op[1])} < {R(op[2])});")
        elif name == "F64_EQ":
            lines.append(f"    {W(op[0])} = ({R(op[1])} == {R(op[2])});")
        elif name == "I64_TO_F64":
            lines.append(f"    {W(op[0])} = (double){R(op[1])};")
        elif name == "F64_TO_I64":
            lines.append(
                f"    if (!isfinite({R(op[1])}) ||"
                f" {R(op[1])} >= 9223372036854775808.0 ||"
                f" {R(op[1])} <= -9223372036854775809.0) nx_trap(0x64);"
                f" {W(op[0])} = (int64_t){R(op[1])};")
        elif name == "F64_SQRT":
            if fsigns[pc] and fsigns[pc][op[1]]:
                lines.append(f"    {W(op[0])} = sqrt({R(op[1])});")
            else:
                lines.append(
                    f"    if ({R(op[1])} < 0) nx_trap(0x65);"
                    f" {W(op[0])} = sqrt({R(op[1])});")
        elif name == "F64_TO_TEXT":
            lines.append(f"    {W(op[0])} = nx_ftoa({R(op[1])});")
        elif name == "TEXT_CONCAT":
            lines.append(
                f"    {W(op[0])} = nx_concat({R(op[1])}, {R(op[2])});")
        elif name == "TEXT_LEN":
            lines.append(f"    {W(op[0])} = nx_text_len({R(op[1])});")
        elif name == "TEXT_CHAR":
            lines.append(
                f"    {W(op[0])} = nx_text_char({R(op[1])}, {R(op[2])});")
        elif name == "TEXT_SLICE":
            lines.append(
                f"    {W(op[0])} = nx_text_slice({R(op[1])}, {R(op[2])},"
                f" {R(op[3])});")
        elif name == "TEXT_ESCAPE_HTML":
            lines.append(f"    {W(op[0])} = nx_escape({R(op[1])});")
        elif name == "TEXT_EQ":
            lines.append(
                f"    {W(op[0])} = nx_text_eq({R(op[1])}, {R(op[2])});")
        elif name == "TEXT_FIND":
            lines.append(
                f"    {W(op[0])} = nx_find({R(op[1])}, {R(op[2])});")
        elif name == "TEXT_JOIN":
            lines.append(
                f"    {W(op[0])} = nx_join({R(op[1])}, {R(op[2])});")
        elif name == "TEXT_SPLIT":
            lines.append(
                f"    {W(op[0])} = nx_split({R(op[1])}, {R(op[2])});")
        elif name == "U64_TO_TOKEN":
            lines.append(f"    {W(op[0])} = nx_from_int({R(op[1])});")
        elif name == "TOKEN_TO_TEXT":
            lines.append(f"    {W(op[0])} = {R(op[1])};")
        elif name == "TEXT_TO_U64":
            lines.append(f"    {W(op[0])} = nx_parse_u64({R(op[1])});")
        elif name == "LIST_NEW":
            lines.append(f"    {W(op[0])} = nx_list_new();")
        elif name == "LIST_PUSH":
            vt = states[pc][op[1]]
            vt = _INT if vt == _UNK else vt
            lines.append(
                f"    {{ NxVal _v = {{0}}; _v.tag = {_CTAG[vt]};"
                f" _v.{_CFIELD[vt]} = {R(op[1])};"
                f" nx_list_push({R(op[0])}, _v); }}")
        elif name == "LIST_SET":
            vt = states[pc][op[2]]
            vt = _INT if vt == _UNK else vt
            lines.append(
                f"    {{ NxVal _v = {{0}}; _v.tag = {_CTAG[vt]};"
                f" _v.{_CFIELD[vt]} = {R(op[2])};"
                f" nx_list_set({R(op[0])}, {R(op[1])}, _v); }}")
        elif name == "LIST_GET":
            dk = after[pc][op[0]]
            lines.append(
                f"    {W(op[0])} = nx_list_get({R(op[1])}, {R(op[2])})"
                f".{_CFIELD[dk]};")
        elif name == "LIST_LEN":
            lines.append(f"    {W(op[0])} = {R(op[1])}->len;")
        elif name == "LIST_POP":
            dk = after[pc][op[0]]
            lines.append(
                f"    if ({R(op[1])}->len == 0) nx_trap(0x57);"
                f" {W(op[0])} = {R(op[1])}->data[--{R(op[1])}->len]"
                f".{_CFIELD[dk]};")
        elif name == "LIST_SORT":
            lines.append(f"    {W(op[0])} = nx_list_sorted({R(op[1])});")
        elif name == "LIST_REV":
            lines.append(
                f"    {W(op[0])} = nx_list_reversed({R(op[1])});")
        elif name == "TEXT_BUILDER_NEW":
            if pc in promoted_new:
                lines.append(
                    f"    NxSegBlock *bh{pc} = nx_segblock_new(),"
                    f" *bt{pc} = bh{pc};")
                lines.append(
                    f"    int64_t bl{pc} = 0, bp{pc} = 0;")
                lines.append(
                    f"    NxSeg *bs{pc} = (NxSeg *)0;")
            else:
                lines.append(f"    {W(op[0])} = nx_builder_new();")
        elif name == "TEXT_BUILDER_ADD":
            k = promo_of(pc, op[0])
            if k is not None:
                ch = R(op[1])
                lines.append(
                    f"    if (bl{k} + {ch}->len > 1048576)"
                    f" nx_trap(0x6F);")
                lines.append(
                    f"    if ({ch}->len) {{"
                    f" NxSeg *_ls = bs{k};"
                    f" if (_ls && _ls->data == {ch}->data"
                    f" && _ls->len == {ch}->len) _ls->rep++;"
                    f" else if (_ls && _ls->rep == 1"
                    f" && _ls->data + _ls->len == {ch}->data)"
                    f" _ls->len += {ch}->len;"
                    f" else {{"
                    f" if (bt{k}->n == 512) {{"
                    f" bt{k}->next = nx_segblock_new();"
                    f" bt{k} = bt{k}->next; }}"
                    f" _ls = &bt{k}->segs[bt{k}->n];"
                    f" _ls->data = {ch}->data;"
                    f" _ls->len = {ch}->len;"
                    f" _ls->rep = 1;"
                    f" bt{k}->n++; bs{k} = _ls; }}"
                    f" bl{k} += {ch}->len; bp{k} += {ch}->cps; }}")
            else:
                lines.append(
                    f"    nx_builder_add({R(op[0])}, {R(op[1])});")
        elif name == "TEXT_BUILDER_FINISH":
            k = promo_of(pc, op[1])
            if k is not None:
                lines.append(
                    f"    {W(op[0])} = nx_str_from_segments(bh{k},"
                    f" bl{k}, bp{k});")
            else:
                lines.append(
                    f"    {W(op[0])} = nx_builder_finish({R(op[1])});")
        elif name == "JMP":
            lines.append(f"    goto L{op[0]};")
        elif name == "JMP_IF":
            lines.append(f"    if ({R(op[0])}) goto L{op[1]};")
        elif name == "CALL":
            dst, callee, base, cnt = op
            if callee in cand:
                args = ", ".join(R(base + i) for i in range(cnt))
                lines.append("    if (++nx_depth > 64) nx_trap(252);")
                lines.append(f"    {W(dst)} = fn{callee}_t({args});")
                lines.append("    nx_depth--;")
            else:
                decls = []
                for i in range(cnt):
                    at = states[pc][base + i]
                    at = _INT if at == _UNK else at
                    decls.append(
                        f"NxVal _a{i} = {{0}}; _a{i}.tag = {_CTAG[at]};"
                        f" _a{i}.{_CFIELD[at]} = {R(base + i)};")
                args = ", ".join(f"_a{i}" for i in range(cnt))
                dt = after[pc][dst]
                dt = _INT if dt == _UNK else dt
                lines.append("    if (++nx_depth > 64) nx_trap(252);")
                lines.append(
                    "    { " + " ".join(decls)
                    + f" {W(dst)} = fn{callee}({args}).{_CFIELD[dt]}; }}")
                lines.append("    nx_depth--;")
        elif name == "RET":
            lines.append(f"    return {R(op[0])};")
        elif name == "TRAP":
            lines.append(f"    nx_trap({op[0]});")
    lines.append("    nx_trap(255);")
    lines.append("}")
    # boxed wrapper
    params = ", ".join(f"NxVal a{i}" for i in range(argc)) or "void"
    lines.append(f"static NxVal fn{fid}({params}) {{")
    call_args = ", ".join(f"a{i}.{_CFIELD[tt[i]]}" for i in range(argc))
    lines.append(f"    {_CTYPE[ret_t]} _r = fn{fid}_t({call_args});")
    lines.append("    NxVal _w = {0};")
    lines.append(
        f"    _w.tag = {_CTAG[ret_t]}; _w.{_CFIELD[ret_t]} = _r;")
    lines.append("    return _w;")
    lines.append("}")
    return lines


def transpile(text: str, *, runs: int = 1) -> str:
    """NX-S source -> complete C program printing fn0()'s result.

    With runs > 1, main calls fn0() that many times and reports the
    measured nanoseconds per call on stderr. Results accumulate by
    RUNTIME tag (int results sum as ints, float results as doubles,
    other types print the last result) — the static inference can
    misclassify a shared stack slot, the runtime tag cannot.
    """
    sections, pool = parse_nxs_module(text)
    types, rets = _infer(sections)
    raw_types, raw_rets = _infer(sections, default=False)
    unboxed = _unboxed_candidates(sections, raw_types, raw_rets)
    pure = _pure_numeric(sections, raw_types, raw_rets)
    typed = _typed_candidates(sections, raw_types, raw_rets)
    out = [_PREAMBLE]
    out.extend(_pool_decls(pool))
    for fid, argc, ir in sections:
        params = ", ".join(f"NxVal a{i}" for i in range(argc)) or "void"
        out.append(f"static NxVal fn{fid}({params});")
        if fid in unboxed:
            iparams = ", ".join(f"int64_t a{i}" for i in range(argc)) or "void"
            out.append(f"static int64_t fn{fid}_i({iparams});")
        if fid in typed and fid not in unboxed:
            tt = typed[fid][0]
            tparams = ", ".join(f"{_CTYPE[tt[i]]} a{i}"
                                for i in range(argc)) or "void"
            out.append(f"static {_CTYPE[typed[fid][3]]} fn{fid}_t({tparams});")
    for fid, argc, ir in sections:
        if fid in unboxed:
            out.extend(_emit_function_int(fid, argc, ir))
        elif fid in typed:
            _named, _states, _after, _ret = typed[fid]
            out.extend(_emit_function_typed(fid, argc, ir, _named,
                                            _states, _after, _ret,
                                            typed, raw_types))
        else:
            out.extend(_emit_function(fid, argc, ir, types, rets,
                                      pure=fid in pure,
                                      raw_types=raw_types))
    ret_t = rets[0]
    if runs > 1:
        out += [
            "int main(void) {",
            "    struct timespec t0, t1;",
            "    int64_t isum = 0; double fsum = 0; NxVal last = {0};",
            "    clock_gettime(CLOCK_MONOTONIC, &t0);",
            f"    for (int i = 0; i < {runs}; i++) {{",
            "        last = fn0();",
            "        if (last.tag == 3) fsum += last.f;",
            "        else if (last.tag == 0) isum += last.i;",
            "        nx_reset_arena();",
            "    }",
            "    clock_gettime(CLOCK_MONOTONIC, &t1);",
            "    double ns = (t1.tv_sec - t0.tv_sec) * 1e9"
            " + (t1.tv_nsec - t0.tv_nsec);",
            "    if (last.tag == 3) {",
            "        NxStr *fs = nx_ftoa(fsum);",
            "        fwrite(fs->data, 1, (size_t)fs->len, stdout);",
            '        printf("\\n");',
            "    } else if (last.tag == 0) {",
            '        printf("%lld\\n", (long long)isum);',
            "    } else {",
            "        NxVal res = last;",
            _dispatch_print("res"),
            "    }",
            '    fprintf(stderr, "%.1f ns/call\\n", ns / ' + str(runs) + ");",
            "    return 0;",
            "}",
        ]
    else:
        out += ["int main(void) {", _print_stmt(ret_t), "    return 0;", "}"]
    return "\n".join(out) + "\n"


def main(argv):
    runs = 1
    args = list(argv)
    if "--runs" in args:
        i = args.index("--runs")
        runs = int(args[i + 1])
        del args[i:i + 2]
    if len(args) != 1:
        print("usage: nxc.py [--runs N] program.nxs", file=sys.stderr)
        return 2
    sys.stdout.write(transpile(open(args[0]).read(), runs=runs))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
