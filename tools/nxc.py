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
    # v2.1/v2.8/v2.20 maps (Round 23)
    "MAP_NEW", "MAP_SET", "MAP_GET", "MAP_HAS", "MAP_LEN", "MAP_DEL",
    "MAP_VALUES", "MAP_KEYS",
    # v2.11 text sort, v2.13 indirect call, v2.14 regex,
    # v2.21 fold + list sum (Round 23)
    "TEXT_SORT", "CALL_IND", "TEXT_REGEX_FIND", "FOLD", "LIST_SUM",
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
           "F64_LT", "F64_EQ", "F64_TO_I64",
           "MAP_HAS", "MAP_LEN", "LIST_SUM", "TEXT_REGEX_FIND"):
    _TAG[_n] = 0
for _n in ("LOAD_TEXT", "LOAD_CONST", "TEXT_CONCAT", "TEXT_SLICE",
           "TEXT_ESCAPE_HTML", "U64_TO_TOKEN", "F64_TO_TEXT",
           "TEXT_JOIN", "TEXT_BUILDER_FINISH"):
    _TAG[_n] = 1
for _n in ("F64_CONST", "F64_ADD", "F64_SUB", "F64_MUL", "F64_DIV",
           "I64_TO_F64", "F64_SQRT"):
    _TAG[_n] = 3
for _n in ("LIST_NEW", "LIST_SORT", "LIST_REV", "TEXT_SPLIT",
           "TEXT_SORT", "MAP_VALUES", "MAP_KEYS"):
    _TAG[_n] = 2

_INT, _TEXT, _LIST, _UNK, _BAD = "int", "text", "list", "?", "!"
_BUILDER = "builder"
_FLOAT = "float"
_MAP = "map"
_TAG["TEXT_BUILDER_NEW"] = 4
_TAG["MAP_NEW"] = 5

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
typedef struct NxMapS NxMap;
typedef struct { int64_t tag; int64_t i; double f; NxStr *s; NxList *l; NxBuilder *b; NxMap *m; } NxVal;
struct NxListS { int64_t len, cap; NxVal *data; };
typedef struct { NxVal key; NxVal val; } NxMapEntry;
struct NxMapS { int64_t len, cap; NxMapEntry *data; };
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
/* ---- v2.21 LIST_SUM: int elements only, wraps in i64 (the VM's
   Python ints are unbounded; wrap is the documented residual). */
static int64_t nx_list_sum(NxVal lv) {
    if (lv.tag != 2) nx_trap(0x75);
    uint64_t total = 0;
    for (int64_t i = 0; i < lv.l->len; i++) {
        if (lv.l->data[i].tag != 0) nx_trap(0x75);
        total += (uint64_t)lv.l->data[i].i;
    }
    return (int64_t)total;
}
/* ---- v2.11 TEXT_SORT: TEXT elements only. UTF-8 byte order is
   code-point order, so a (memcmp, length) compare reproduces the
   VM's Python str sort exactly. */
static int nx_tcmp(const void *x, const void *y) {
    const NxStr *a = ((const NxVal *)x)->s;
    const NxStr *b = ((const NxVal *)y)->s;
    int64_t n = a->len < b->len ? a->len : b->len;
    int c = n ? memcmp(a->data, b->data, (size_t)n) : 0;
    if (c) return c;
    return (a->len > b->len) - (a->len < b->len);
}
static NxList *nx_text_sorted(NxVal lv) {
    if (lv.tag != 2) nx_trap(0x69);
    for (int64_t i = 0; i < lv.l->len; i++)
        if (lv.l->data[i].tag != 1) nx_trap(0x69);
    NxList *s = nx_list_new();
    for (int64_t i = 0; i < lv.l->len; i++) nx_list_push(s, lv.l->data[i]);
    qsort(s->data, (size_t)s->len, sizeof(NxVal), nx_tcmp);
    return s;
}
/* ---- maps (v2.1/v2.8/v2.20): insertion-ordered entry array with
   linear search (the 4096-entry cap bounds the scan). Key equality
   mirrors the Python dict: ints by value, texts by content, and an
   integral float matches the equal int key (1.0 in {1: ...} is
   True in the VM). Stored keys are int or TEXT only; TEXT keys
   must be SAFE_TOKEN-shaped on write, exactly as the VM requires. */
static NxMap *nx_map_new(void) {
    NxMap *m = nx_alloc(sizeof(NxMap));
    m->len = 0; m->cap = 8;
    m->data = malloc(8 * sizeof(NxMapEntry));
    if (!m->data) nx_trap(250);
    return m;
}
static int nx_safe_token(const NxStr *s) {
    if (s->len < 1 || s->len > 48) return 0;
    for (int64_t i = 0; i < s->len; i++) {
        char c = s->data[i];
        if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z')
              || (c >= '0' && c <= '9') || c == '-' || c == '.'
              || c == '_' || c == ':' || c == '+'))
            return 0;
    }
    return 1;
}
static int64_t nx_map_find(NxMap *m, NxVal key) {
    int64_t ikey = 0, have_i = 0;
    if (key.tag == 0) { ikey = key.i; have_i = 1; }
    else if (key.tag == 3 && isfinite(key.f)
             && key.f >= -9223372036854775808.0
             && key.f < 9223372036854775808.0
             && key.f == (double)(int64_t)key.f) {
        ikey = (int64_t)key.f; have_i = 1;
    }
    for (int64_t i = 0; i < m->len; i++) {
        NxVal k = m->data[i].key;
        if (have_i && k.tag == 0 && k.i == ikey) return i;
        if (key.tag == 1 && k.tag == 1 && k.s->len == key.s->len
            && (key.s->len == 0
                || memcmp(k.s->data, key.s->data,
                          (size_t)key.s->len) == 0))
            return i;
    }
    return -1;
}
static NxMap *nx_as_map(NxVal v, int code) {
    if (v.tag != 5) nx_trap(code);
    return v.m;
}
static void nx_map_set(NxVal mv, NxVal key, NxVal val) {
    NxMap *m = nx_as_map(mv, 0x45);
    if (key.tag == 1) { if (!nx_safe_token(key.s)) nx_trap(0x45); }
    else if (key.tag != 0) nx_trap(0x45);
    int64_t idx = nx_map_find(m, key);
    if (idx >= 0) { m->data[idx].val = val; return; }
    if (m->len >= 4096) nx_trap(0x45);
    if (m->len == m->cap) {
        m->cap *= 2;
        m->data = realloc(m->data,
                          (size_t)m->cap * sizeof(NxMapEntry));
        if (!m->data) nx_trap(250);
    }
    m->data[m->len].key = key;
    m->data[m->len].val = val;
    m->len++;
}
static NxVal nx_map_get(NxVal mv, NxVal key) {
    NxMap *m = nx_as_map(mv, 0x46);
    int64_t idx = nx_map_find(m, key);
    if (idx < 0) nx_trap(0x46);
    return m->data[idx].val;
}
static int64_t nx_map_has(NxVal mv, NxVal key) {
    return nx_map_find(nx_as_map(mv, 0x47), key) >= 0;
}
static int64_t nx_map_len(NxVal mv) {
    return nx_as_map(mv, 0x5A)->len;
}
static void nx_map_del(NxVal mv, NxVal key) {
    NxMap *m = nx_as_map(mv, 0x5B);
    int64_t idx = nx_map_find(m, key);
    if (idx < 0) nx_trap(0x5B);
    memmove(&m->data[idx], &m->data[idx + 1],
            (size_t)(m->len - idx - 1) * sizeof(NxMapEntry));
    m->len--;
}
static NxList *nx_map_values(NxVal mv) {
    NxMap *m = nx_as_map(mv, 0x72);
    NxList *l = nx_list_new();
    for (int64_t i = 0; i < m->len; i++) nx_list_push(l, m->data[i].val);
    return l;
}
static NxList *nx_map_keys(NxVal mv) {
    NxMap *m = nx_as_map(mv, 0x73);
    NxList *l = nx_list_new();
    for (int64_t i = 0; i < m->len; i++) nx_list_push(l, m->data[i].key);
    return l;
}
/* ---- v2.14 regex (nxregex.py port): Thompson NFA simulation,
   O(text x states), no backtracking, so ReDoS is impossible by
   construction. The parser, the {n,m} expansion and the leftmost
   search replicate the Python engine exactly; anything outside
   the supported subset traps (0x6D), never silently mis-matches. */
typedef struct RxPredS {
    int64_t nranges, nchars, nclasses;
    int32_t *ranges;   /* (lo, hi) code-point pairs */
    int32_t *chars;
    int8_t *cls_name;  /* 'd' / 'w' / 's' */
    int8_t *cls_neg;
    int negated;
} RxPred;
typedef struct RxNodeS RxNode;
struct RxNodeS {
    int kind;          /* 0 pred, 1 bol, 2 eol, 3 seq, 4 alt,
                          5 star, 6 plus, 7 opt */
    RxPred *pred;
    RxNode **kids;
    int64_t nkids;
};
typedef struct { int op; RxPred *pred; int64_t a, b; } RxInst;
/* op: 0 char (a = next), 1 split (a, b), 2 jmp (a = next),
   3 bol (a = next), 4 eol (a = next), 5 match */
static int32_t *nx_cps(const NxStr *s, int64_t *out_n) {
    int32_t *cps = nx_alloc(sizeof(int32_t)
                            * (size_t)(s->cps > 0 ? s->cps : 1));
    int64_t n = 0;
    for (int64_t i = 0; i < s->len; ) {
        unsigned char c = (unsigned char)s->data[i];
        if (c < 0x80) { cps[n++] = c; i += 1; continue; }
        int extra = (c >= 0xF0) ? 3 : (c >= 0xE0) ? 2 : 1;
        int32_t cp = c & (0x7F >> (extra + 1));
        for (int k = 1; k <= extra && i + k < s->len; k++)
            cp = (cp << 6) | ((unsigned char)s->data[i + k] & 0x3F);
        cps[n++] = cp;
        i += extra + 1;
    }
    *out_n = n;
    return cps;
}
static RxPred *rx_pred_new(int64_t cap) {
    RxPred *p = nx_alloc(sizeof(RxPred));
    p->nranges = 0; p->nchars = 0; p->nclasses = 0;
    p->ranges = nx_alloc(sizeof(int32_t) * 2
                         * (size_t)(cap > 0 ? cap : 1));
    p->chars = nx_alloc(sizeof(int32_t) * (size_t)(cap > 0 ? cap : 1));
    p->cls_name = nx_alloc(sizeof(int8_t) * (size_t)(cap > 0 ? cap : 1));
    p->cls_neg = nx_alloc(sizeof(int8_t) * (size_t)(cap > 0 ? cap : 1));
    p->negated = 0;
    return p;
}
static RxNode *rx_node_new(int kind, int64_t cap) {
    RxNode *nd = nx_alloc(sizeof(RxNode));
    nd->kind = kind; nd->pred = NULL; nd->nkids = 0;
    nd->kids = nx_alloc(sizeof(RxNode *) * (size_t)(cap > 0 ? cap : 1));
    return nd;
}
static RxNode *rx_pred_node(RxPred *p) {
    RxNode *nd = rx_node_new(0, 0);
    nd->pred = p;
    return nd;
}
static RxNode *rx_char_node(int32_t ch) {
    RxPred *p = rx_pred_new(1);
    p->chars[p->nchars++] = ch;
    p->nranges = -1;  /* marker: exact-char predicate */
    RxNode *nd = rx_node_new(0, 0);
    nd->pred = p;
    return nd;
}
typedef struct { const int32_t *s; int64_t n; int64_t i; } RxParser;
static int32_t rx_peek(RxParser *p) {
    return p->i < p->n ? p->s[p->i] : -1;
}
static RxNode *rx_parse_alt(RxParser *p);
/* escape in a non-class context -> predicate node */
static RxNode *rx_escape_pred(RxParser *p) {
    if (p->i >= p->n) nx_trap(0x6D);
    int32_t ch = p->s[p->i++];
    if (ch == 'd' || ch == 'w' || ch == 's'
        || ch == 'D' || ch == 'W' || ch == 'S') {
        RxPred *pr = rx_pred_new(1);
        pr->cls_name[0] = (int8_t)(ch | 0x20);
        pr->cls_neg[0] = (ch >= 'A' && ch <= 'Z') ? 1 : 0;
        pr->nclasses = 1;
        return rx_pred_node(pr);
    }
    int32_t lit = ch == 'n' ? '\n' : ch == 't' ? '\t'
                : ch == 'r' ? '\r' : ch;
    return rx_char_node(lit);
}
/* escape inside [...]: returns 0 = class ref (name/neg set),
   1 = literal char (*ch set) */
static int rx_escape_class(RxParser *p, int8_t *name, int8_t *neg,
                           int32_t *ch) {
    if (p->i >= p->n) nx_trap(0x6D);
    int32_t c = p->s[p->i++];
    if (c == 'd' || c == 'w' || c == 's'
        || c == 'D' || c == 'W' || c == 'S') {
        *name = (int8_t)(c | 0x20);
        *neg = (c >= 'A' && c <= 'Z') ? 1 : 0;
        return 0;
    }
    *ch = c == 'n' ? '\n' : c == 't' ? '\t' : c == 'r' ? '\r' : c;
    return 1;
}
static RxPred *rx_parse_class(RxParser *p) {
    /* p->s[p->i] == '[' on entry */
    p->i++;
    RxPred *pr = rx_pred_new(p->n + 1);
    if (rx_peek(p) == '^') { pr->negated = 1; p->i++; }
    int first = 1;
    for (;;) {
        if (p->i >= p->n) nx_trap(0x6D);
        if (p->s[p->i] == ']' && !first) { p->i++; break; }
        first = 0;
        int32_t lo;
        if (p->s[p->i] == '\\') {
            int8_t nm, ng; int32_t ec;
            p->i++;
            if (rx_escape_class(p, &nm, &ng, &ec) == 0) {
                pr->cls_name[pr->nclasses] = nm;
                pr->cls_neg[pr->nclasses] = ng;
                pr->nclasses++;
                continue;
            }
            lo = ec;
        } else {
            lo = p->s[p->i++];
        }
        if (rx_peek(p) == '-' && p->i + 1 < p->n
            && p->s[p->i + 1] != ']') {
            p->i++;
            int32_t hi = p->s[p->i];
            if (hi == '\\') {
                int8_t nm, ng; int32_t ec;
                p->i++;
                if (rx_escape_class(p, &nm, &ng, &ec) != 1)
                    nx_trap(0x6D);
                hi = ec;
            } else {
                p->i++;
            }
            if (hi < lo) nx_trap(0x6D);
            pr->ranges[2 * pr->nranges] = lo;
            pr->ranges[2 * pr->nranges + 1] = hi;
            pr->nranges++;
        } else {
            pr->chars[pr->nchars++] = lo;
        }
    }
    return pr;
}
static RxNode *rx_parse_atom(RxParser *p) {
    int32_t ch = p->s[p->i];
    if (ch == '(') {
        p->i++;
        RxNode *nd = rx_parse_alt(p);
        if (rx_peek(p) != ')') nx_trap(0x6D);
        p->i++;
        return nd;
    }
    if (ch == '[') return rx_pred_node(rx_parse_class(p));
    if (ch == '.') {
        p->i++;
        RxPred *pr = rx_pred_new(1);
        pr->negated = 1;
        return rx_pred_node(pr);
    }
    if (ch == '^') { p->i++; return rx_node_new(1, 0); }
    if (ch == '$') { p->i++; return rx_node_new(2, 0); }
    if (ch == '\\') { p->i++; return rx_escape_pred(p); }
    if (ch == '*' || ch == '+' || ch == '?' || ch == '{')
        nx_trap(0x6D);
    p->i++;
    return rx_char_node(ch);
}
static RxNode *rx_expand(RxNode *node, int64_t lo, int64_t hi) {
    /* hi < 0 means unbounded */
    if (hi < 0) {
        if (lo == 0) {
            RxNode *nd = rx_node_new(5, 1);
            nd->kids[nd->nkids++] = node;
            return nd;
        }
        RxNode *seq = rx_node_new(3, lo + 1);
        for (int64_t k = 0; k < lo - 1; k++)
            seq->kids[seq->nkids++] = node;
        RxNode *plus = rx_node_new(6, 1);
        plus->kids[plus->nkids++] = node;
        seq->kids[seq->nkids++] = plus;
        return seq->nkids == 1 ? plus : seq;
    }
    RxNode *seq = rx_node_new(3, hi + 1);
    for (int64_t k = 0; k < lo; k++) seq->kids[seq->nkids++] = node;
    for (int64_t k = lo; k < hi; k++) {
        RxNode *opt = rx_node_new(7, 1);
        opt->kids[opt->nkids++] = node;
        seq->kids[seq->nkids++] = opt;
    }
    if (seq->nkids == 0) return seq;
    return seq->nkids == 1 ? seq->kids[0] : seq;
}
static int64_t rx_parse_int(RxParser *p, int64_t from, int64_t to) {
    /* Python int(): surrounding whitespace, optional sign, digits */
    int64_t i = from;
    while (i < to && (p->s[i] == ' ' || p->s[i] == '\t'
                      || p->s[i] == '\n' || p->s[i] == '\r'
                      || p->s[i] == 0x0B || p->s[i] == 0x0C)) i++;
    int neg = 0;
    if (i < to && (p->s[i] == '+' || p->s[i] == '-')) {
        neg = p->s[i] == '-';
        i++;
    }
    int64_t v = 0; int digits = 0;
    while (i < to && p->s[i] >= '0' && p->s[i] <= '9') {
        v = v * 10 + (p->s[i] - '0');
        if (v > (1LL << 40)) nx_trap(0x6D);
        i++; digits++;
    }
    while (i < to && (p->s[i] == ' ' || p->s[i] == '\t'
                      || p->s[i] == '\n' || p->s[i] == '\r'
                      || p->s[i] == 0x0B || p->s[i] == 0x0C)) i++;
    if (!digits || i != to) nx_trap(0x6D);
    return neg ? -v : v;
}
static RxNode *rx_parse_repeat(RxParser *p) {
    RxNode *node = rx_parse_atom(p);
    int32_t ch = rx_peek(p);
    if (ch == '*' || ch == '+' || ch == '?') {
        p->i++;
        if (ch == '*') return rx_expand(node, 0, -1);
        if (ch == '+') return rx_expand(node, 1, -1);
        return rx_expand(node, 0, 1);
    }
    if (ch == '{') {
        int64_t j = -1;
        for (int64_t k = p->i; k < p->n; k++)
            if (p->s[k] == '}') { j = k; break; }
        if (j < 0) nx_trap(0x6D);
        int64_t comma = -1;
        for (int64_t k = p->i + 1; k < j; k++)
            if (p->s[k] == ',') { comma = k; break; }
        int64_t lo, hi;
        if (comma >= 0) {
            lo = comma == p->i + 1
                 ? 0 : rx_parse_int(p, p->i + 1, comma);
            hi = comma + 1 == j
                 ? -1 : rx_parse_int(p, comma + 1, j);
        } else {
            lo = hi = j == p->i + 1
                      ? -1 : rx_parse_int(p, p->i + 1, j);
        }
        if (lo < 0 || lo > 1000 || (hi >= 0 && (hi < lo || hi > 1000)))
            nx_trap(0x6D);
        p->i = j + 1;
        return rx_expand(node, lo, hi);
    }
    return node;
}
static RxNode *rx_parse_concat(RxParser *p) {
    RxNode *seq = rx_node_new(3, p->n + 1);
    while (p->i < p->n) {
        int32_t ch = p->s[p->i];
        if (ch == '|' || ch == ')') break;
        seq->kids[seq->nkids++] = rx_parse_repeat(p);
    }
    return seq;
}
static RxNode *rx_parse_alt(RxParser *p) {
    RxNode *alt = rx_node_new(4, p->n + 1);
    alt->kids[alt->nkids++] = rx_parse_concat(p);
    while (rx_peek(p) == '|') {
        p->i++;
        alt->kids[alt->nkids++] = rx_parse_concat(p);
    }
    return alt->nkids == 1 ? alt->kids[0] : alt;
}
typedef struct RxOutS { int64_t pc; int slot; struct RxOutS *next; }
    RxOut;
typedef struct { RxOut *head, *tail; } RxOutList;
static void rx_out_add(RxOutList *l, int64_t pc, int slot) {
    RxOut *o = nx_alloc(sizeof(RxOut));
    o->pc = pc; o->slot = slot; o->next = NULL;
    if (l->tail) l->tail->next = o; else l->head = o;
    l->tail = o;
}
static void rx_out_patch(RxInst *code, RxOutList *l, int64_t target) {
    for (RxOut *o = l->head; o; o = o->next) {
        if (o->slot == 0) code[o->pc].a = target;
        else code[o->pc].b = target;
    }
}
static int64_t rx_emit(RxNode *node, RxInst *code, int64_t *count,
                       RxOutList *outs) {
    int64_t pc;
    switch (node->kind) {
    case 0:
        pc = (*count)++;
        code[pc].op = 0; code[pc].pred = node->pred;
        code[pc].a = -1; code[pc].b = -1;
        outs->head = outs->tail = NULL;
        rx_out_add(outs, pc, 0);
        return pc;
    case 1: case 2:
        pc = (*count)++;
        code[pc].op = node->kind == 1 ? 3 : 4;
        code[pc].pred = NULL; code[pc].a = -1; code[pc].b = -1;
        outs->head = outs->tail = NULL;
        rx_out_add(outs, pc, 0);
        return pc;
    case 3: {
        if (node->nkids == 0) {
            pc = (*count)++;
            code[pc].op = 2; code[pc].pred = NULL;
            code[pc].a = -1; code[pc].b = -1;
            outs->head = outs->tail = NULL;
            rx_out_add(outs, pc, 0);
            return pc;
        }
        RxOutList cur = {NULL, NULL};
        int64_t start = rx_emit(node->kids[0], code, count, &cur);
        for (int64_t k = 1; k < node->nkids; k++) {
            RxOutList nxt = {NULL, NULL};
            int64_t s2 = rx_emit(node->kids[k], code, count, &nxt);
            rx_out_patch(code, &cur, s2);
            cur = nxt;
        }
        *outs = cur;
        return start;
    }
    case 4: {
        RxOutList all = {NULL, NULL};
        int64_t *starts = nx_alloc(sizeof(int64_t)
                                   * (size_t)node->nkids);
        for (int64_t k = 0; k < node->nkids; k++) {
            RxOutList o = {NULL, NULL};
            starts[k] = rx_emit(node->kids[k], code, count, &o);
            if (o.head) {
                if (all.tail) all.tail->next = o.head;
                else all.head = o.head;
                all.tail = o.tail;
            }
        }
        int64_t start = starts[node->nkids - 1];
        for (int64_t k = node->nkids - 2; k >= 0; k--) {
            pc = (*count)++;
            code[pc].op = 1; code[pc].pred = NULL;
            code[pc].a = starts[k]; code[pc].b = start;
            start = pc;
        }
        *outs = all;
        return start;
    }
    case 5: case 6: case 7: {
        RxOutList o = {NULL, NULL};
        int64_t s = rx_emit(node->kids[0], code, count, &o);
        pc = (*count)++;
        code[pc].op = 1; code[pc].pred = NULL;
        code[pc].a = s; code[pc].b = -1;
        rx_out_patch(code, &o, pc);
        if (node->kind == 5) {
            outs->head = outs->tail = NULL;
            rx_out_add(outs, pc, 1);
            return pc;
        }
        if (node->kind == 6) {
            outs->head = outs->tail = NULL;
            rx_out_add(outs, pc, 1);
            return s;
        }
        /* opt: continuation is the sub's outs plus the split's b */
        o.tail->next = NULL;
        RxOutList res = o;
        rx_out_add(&res, pc, 1);
        *outs = res;
        return pc;
    }
    }
    nx_trap(0x6D);
    return -1;
}
static int rx_class_inside(int8_t name, int32_t ch) {
    if (name == 'd') return ch >= '0' && ch <= '9';
    if (name == 'w')
        return (ch >= '0' && ch <= '9') || (ch >= 'A' && ch <= 'Z')
            || (ch >= 'a' && ch <= 'z') || ch == '_';
    return ch == ' ' || ch == '\t' || ch == '\n' || ch == '\r'
        || ch == 0x0B || ch == 0x0C;
}
static int rx_pred_match(RxPred *p, int32_t ch) {
    if (p->nranges < 0) return p->nchars > 0 && p->chars[0] == ch;
    int hit = 0;
    for (int64_t j = 0; j < p->nchars && !hit; j++)
        if (p->chars[j] == ch) hit = 1;
    for (int64_t j = 0; j < p->nranges && !hit; j++)
        if (p->ranges[2 * j] <= ch && ch <= p->ranges[2 * j + 1])
            hit = 1;
    for (int64_t j = 0; j < p->nclasses && !hit; j++)
        if (rx_class_inside(p->cls_name[j], ch) != p->cls_neg[j])
            hit = 1;
    return hit != p->negated;
}
static void rx_closure(RxInst *code, int64_t *states, int64_t pc,
                       int64_t start, int64_t pos, int64_t n,
                       int64_t *stack) {
    int64_t sp = 0;
    stack[sp++] = pc;
    while (sp > 0) {
        int64_t q = stack[--sp];
        if (states[q] != INT64_MAX && states[q] <= start) continue;
        states[q] = start;
        RxInst *in = &code[q];
        if (in->op == 1) {
            stack[sp++] = in->a;
            stack[sp++] = in->b;
        } else if (in->op == 2) {
            stack[sp++] = in->a;
        } else if (in->op == 3) {
            if (pos == 0) stack[sp++] = in->a;
        } else if (in->op == 4) {
            if (pos == n) stack[sp++] = in->a;
        }
    }
}
static int64_t nx_rxf(const NxStr *text_s, const NxStr *pat_s) {
    int64_t pn;
    int32_t *pat = nx_cps(pat_s, &pn);
    if (pn > 128) nx_trap(0x6D);
    RxParser p = {pat, pn, 0};
    RxNode *ast = rx_parse_alt(&p);
    if (p.i != pn) nx_trap(0x6D);
    RxInst *code = nx_alloc(sizeof(RxInst) * 4200);
    int64_t count = 0;
    RxOutList outs = {NULL, NULL};
    int64_t start_pc = rx_emit(ast, code, &count, &outs);
    int64_t match_pc = count++;
    code[match_pc].op = 5; code[match_pc].pred = NULL;
    code[match_pc].a = -1; code[match_pc].b = -1;
    rx_out_patch(code, &outs, match_pc);
    if (count > 2048) nx_trap(0x6D);
    int64_t tn;
    int32_t *text = nx_cps(text_s, &tn);
    int64_t *cur = nx_alloc(sizeof(int64_t) * (size_t)count);
    int64_t *nxt = nx_alloc(sizeof(int64_t) * (size_t)count);
    int64_t *stack = nx_alloc(sizeof(int64_t)
                              * (size_t)(2 * count + 2));
    for (int64_t j = 0; j < count; j++) cur[j] = INT64_MAX;
    int64_t best = -1;
    for (int64_t pos = 0; pos <= tn; pos++) {
        rx_closure(code, cur, start_pc, pos, pos, tn, stack);
        for (int64_t q = 0; q < count; q++) {
            if (cur[q] != INT64_MAX && code[q].op == 5
                && (best < 0 || cur[q] < best))
                best = cur[q];
        }
        if (best >= 0) {
            int all_ge = 1;
            for (int64_t q = 0; q < count; q++) {
                if (cur[q] == INT64_MAX) continue;
                if (cur[q] > best) { cur[q] = INT64_MAX; continue; }
                if (cur[q] < best) all_ge = 0;
            }
            if (all_ge) return best;
        }
        if (pos == tn) break;
        for (int64_t j = 0; j < count; j++) nxt[j] = INT64_MAX;
        int32_t ch = text[pos];
        for (int64_t q = 0; q < count; q++) {
            if (cur[q] == INT64_MAX) continue;
            RxInst *in = &code[q];
            if (in->op == 0 && rx_pred_match(in->pred, ch))
                rx_closure(code, nxt, in->a, cur[q], pos + 1, tn,
                           stack);
        }
        int64_t *tmp = cur; cur = nxt; nxt = tmp;
    }
    return best;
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
                              "LIST_GET", "LIST_LEN",
                              "MAP_HAS", "MAP_LEN", "LIST_SUM",
                              "TEXT_REGEX_FIND"):
                    changed |= set_t(fid, op[0], _INT)
                elif name in ("TEXT_CONCAT", "TEXT_SLICE",
                              "TEXT_ESCAPE_HTML", "U64_TO_TOKEN",
                              "TOKEN_TO_TEXT", "TEXT_JOIN"):
                    changed |= set_t(fid, op[0], _TEXT)
                elif name in ("LIST_NEW", "LIST_SORT", "TEXT_SPLIT",
                              "TEXT_SORT", "MAP_VALUES", "MAP_KEYS"):
                    changed |= set_t(fid, op[0], _LIST)
                elif name == "MAP_NEW":
                    changed |= set_t(fid, op[0], _MAP)
                elif name == "FOLD":
                    # the accumulator starts as the init value; the
                    # callee's return type is dynamic (indirect), so
                    # the init register's kind is the sound estimate
                    changed |= set_t(fid, op[0], tt[op[2]])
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
        elif name == "MAP_NEW":
            lines.append(f"    r{op[0]}.m = nx_map_new();")
        elif name == "MAP_SET":
            lines.append(
                f"    nx_map_set(r{op[0]}, r{op[1]}, r{op[2]});")
        elif name == "MAP_GET":
            lines.append(
                f"    r{op[0]} = nx_map_get(r{op[1]}, r{op[2]});")
        elif name == "MAP_HAS":
            lines.append(
                f"    r{op[0]}.i = nx_map_has(r{op[1]}, r{op[2]});")
        elif name == "MAP_LEN":
            lines.append(f"    r{op[0]}.i = nx_map_len(r{op[1]});")
        elif name == "MAP_DEL":
            lines.append(
                f"    nx_map_del(r{op[0]}, r{op[1]});")
        elif name == "MAP_VALUES":
            lines.append(
                f"    r{op[0]}.l = nx_map_values(r{op[1]});")
        elif name == "MAP_KEYS":
            lines.append(f"    r{op[0]}.l = nx_map_keys(r{op[1]});")
        elif name == "TEXT_SORT":
            lines.append(
                f"    r{op[0]}.l = nx_text_sorted(r{op[1]});")
        elif name == "LIST_SUM":
            lines.append(
                f"    r{op[0]}.i = nx_list_sum(r{op[1]});")
        elif name == "TEXT_REGEX_FIND":
            lines.append(
                f"    if (r{op[1]}.tag != 1 || r{op[2]}.tag != 1)"
                f" nx_trap(0x6D);")
            lines.append(
                f"    r{op[0]}.i = nx_rxf(r{op[1]}.s, r{op[2]}.s);")
        elif name == "CALL_IND":
            dst, freg, base, cnt = op
            args = ", ".join(f"r{base + i}" for i in range(cnt)) or "0"
            lines.append(f"    if (r{freg}.tag != 0) nx_trap(0x6C);")
            lines.append("    if (++nx_depth > 64) nx_trap(252);")
            lines.append(
                f"    {{ NxVal _ia[{max(cnt, 1)}] = {{{args}}};"
                f" r{dst} = nx_call_ind(r{freg}.i, _ia, {cnt}); }}")
            lines.append("    nx_depth--;")
        elif name == "FOLD":
            dst, lreg, ireg, freg = op
            lines.append(
                f"    {{ NxVal _acc = r{ireg};"
                f" if (r{freg}.tag != 0"
                f" || nx_fid_argc(r{freg}.i) != 2) nx_trap(0x74);"
                f" if (r{lreg}.tag != 2) nx_trap(0x74);"
                f" NxList *_fl = r{lreg}.l; int64_t _fn = _fl->len;"
                f" NxVal *_snap = nx_alloc(sizeof(NxVal)"
                f" * (_fn > 0 ? _fn : 1));"
                f" if (_fn) memcpy(_snap, _fl->data,"
                f" sizeof(NxVal) * (size_t)_fn);"
                f" for (int64_t _fi = 0; _fi < _fn; _fi++) {{"
                f" NxVal _fa[2]; _fa[0] = _acc; _fa[1] = _snap[_fi];"
                f" if (++nx_depth > 64) nx_trap(252);"
                f" _acc = nx_call_ind(r{freg}.i, _fa, 2);"
                f" nx_depth--; }}"
                f" r{dst} = _acc; }}")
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
        f'    }} else if ({var}.tag == 5) {{\n'
        '        printf("{");\n'
        f'        for (int64_t i = 0; i < {var}.m->len; i++) {{\n'
        f'            NxVal k = {var}.m->data[i].key;'
        f' NxVal v = {var}.m->data[i].val;\n'
        '            if (i) printf(",");\n'
        '            if (k.tag == 1) fwrite(k.s->data, 1,'
        ' (size_t)k.s->len, stdout);\n'
        '            else printf("%lld", (long long)k.i);\n'
        '            printf(":");\n'
        '            if (v.tag == 1) fwrite(v.s->data, 1,'
        ' (size_t)v.s->len, stdout);\n'
        '            else if (v.tag == 3) { NxStr *fs = nx_ftoa(v.f);'
        ' fwrite(fs->data, 1, (size_t)fs->len, stdout); }\n'
        '            else printf("%lld", (long long)v.i);\n'
        '        }\n'
        '        printf("}\\n");\n'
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
    "TEXT_SORT", "LIST_SUM",
    "TEXT_BUILDER_NEW", "TEXT_BUILDER_ADD", "TEXT_BUILDER_FINISH",
}

_RESULT_KIND = {}
for _n in ("U64_CONST", "I64_ADD", "I64_SUB", "I64_MUL", "I64_DIV",
           "I64_MOD", "I64_EQ", "I64_LT", "I64_NE", "I64_LE",
           "I64_NOT", "I64_AND", "I64_OR", "I64_XOR", "I64_SHL",
           "I64_SHR", "TEXT_LEN", "TEXT_CHAR", "TEXT_EQ",
           "TEXT_FIND", "TEXT_TO_U64", "LIST_GET", "LIST_LEN",
           "LIST_POP", "LIST_SUM", "F64_TO_I64", "F64_LT", "F64_EQ"):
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
        elif name in ("LIST_SORT", "LIST_REV", "TEXT_SORT"):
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
    if name in ("LIST_SORT", "LIST_REV", "TEXT_SORT", "LIST_SUM"):
        return _k(tt, op[1], L)
    if name == "TEXT_BUILDER_ADD":
        return _k(tt, op[0], B) and _k(tt, op[1], T)
    if name == "TEXT_BUILDER_FINISH":
        return _k(tt, op[1], B)
    if name == "JMP_IF":
        return _k(tt, op[0], I)
    return False


def _typed_candidates(sections, raw_types, raw_rets, strict=False):
    """fid -> (named register types, per-pc states, after-states,
    return kind). Derived from the per-pc dataflow, iterated so CALL
    result kinds and parameter kinds settle.

    strict=True when the module dispatches indirectly (CALL_IND /
    FOLD): call sites are then invisible to the analysis, so a
    parameter or return kind that is only a local default (never
    proven by a write inside the function nor by the whole-module
    inference) disqualifies the candidate — the boxed wrapper would
    otherwise extract the wrong NxVal field for values that arrive
    through the dispatcher."""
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
            proven = {}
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
                proven[reg] = bool(kinds)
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
            ret_proven = bool(rk)
            ret = rk.pop() if rk else _INT
            # Soundness cross-check against the whole-module
            # inference (Round 23): a kind proven different by some
            # call site must not be silently re-typed by the local
            # default — an identity function over a list used to
            # receive an int64_t signature and segfault. Fail
            # closed to the boxed path.
            for i in range(argc):
                rknd = raw_types[fid][i]
                if rknd == _BAD or (rknd != _UNK
                                    and rknd != named.get(i, _INT)):
                    ok = False
                    break
                if strict and rknd == _UNK and not proven.get(i):
                    ok = False
                    break
            if not ok:
                continue
            rknd = raw_rets.get(fid, _UNK)
            if rknd == _BAD or (rknd != _UNK and rknd != ret):
                continue
            if strict and rknd == _UNK and not ret_proven:
                continue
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
                "TEXT_SORT", "LIST_SUM",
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
        elif name == "TEXT_SORT":
            lines.append(
                f"    {{ NxVal _v = {{0}}; _v.tag = 2;"
                f" _v.l = {R(op[1])};"
                f" {W(op[0])} = nx_text_sorted(_v); }}")
        elif name == "LIST_SUM":
            lines.append(
                f"    {{ NxVal _v = {{0}}; _v.tag = 2;"
                f" _v.l = {R(op[1])};"
                f" {W(op[0])} = nx_list_sum(_v); }}")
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


def _dispatcher_source(sections):
    """The indirect-call dispatcher used by CALL_IND and FOLD:
    routes an NxVal argument array to the target's boxed wrapper
    (always the real NxVal signature, so no field extraction is
    involved). Unknown ids and argc mismatches trap 0x6C, exactly
    like the VM."""
    lines = ["static int64_t nx_fid_argc(int64_t fid) {",
             "    switch (fid) {"]
    for fid, argc, _ir in sections:
        lines.append(f"    case {fid}: return {argc};")
    lines.append("    default: return -1;")
    lines.append("    }")
    lines.append("}")
    lines.append("static NxVal nx_call_ind(int64_t fid, NxVal *args,"
                 " int64_t argc) {")
    lines.append("    if (nx_fid_argc(fid) != argc) nx_trap(0x6C);")
    lines.append("    switch (fid) {")
    for fid, argc, _ir in sections:
        call_args = ", ".join(f"args[{i}]" for i in range(argc))
        lines.append(f"    case {fid}: return fn{fid}({call_args});")
    lines.append("    }")
    lines.append("    nx_trap(0x6C);")
    lines.append("    { NxVal _z = {0}; return _z; }")
    lines.append("}")
    return "\n".join(lines)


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
    uses_indirect = any(
        ins.name in ("CALL_IND", "FOLD")
        for _fid, _argc, _ir in sections
        for ins in _ir.instructions)
    typed = _typed_candidates(sections, raw_types, raw_rets,
                              strict=uses_indirect)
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
    if uses_indirect:
        out.append(_dispatcher_source(sections))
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
