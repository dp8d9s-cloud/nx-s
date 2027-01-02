"""NX Harrier: a Space Harrier-style pseudo-3D shooter written
entirely in NX-S. The browser runs nxs.mjs; per frame the shim
calls runProgram(gameSource, {cap}) where cap (7,20) hands the
program [stateList, inputBits, frameNo]. The program mutates the
state list in place and returns a flat draw-command list:
  1 x y w h c        rect
  2 x y r c          circle
  3 x1 y1 x2 y2 c w  line
  4 chr x y size c   glyph (JS fillText)
State layout (320 ints) is documented in HARRIER.md.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from nx import with_checksum
from nxasm import assemble
from nxstdlib import STDLIB_SECTIONS

HERE = os.path.dirname(os.path.abspath(__file__))

# ---- state field indices ----
PX, PY, LIVES, SCORE, FRAME, SCROLL, CD, INVULN = range(8)
PHASE, SPAWNT, RNG, SFX, WAVE, KILLS, BEST, SHAKE = 8, 9, 10, 12, 13, 14, 15, 16
STAGE, SKILLS, PUPT = 17, 18, 19
BOSSHP, BOSSX, BOSSY, BOSSZ, BOSST, BOSSMAX = 20, 21, 22, 23, 24, 25
IACT, IX, IY, IZ, STAGET = 26, 27, 28, 29, 30
EB, ES = 32, 8      # enemies: base, stride (14 slots)
BB, BS = 160, 4     # player bullets (10 slots)
XB, XS = 208, 4     # enemy bullets (10 slots)
PB, PS = 256, 5     # particles (12 slots)
STATE_N = 320


def fn(header, body):
    # the NX-S scanner splits on spaces only, so flatten newlines
    return [header] + assemble(body.replace("\n", " ")).split()


# fn1.1 rng(state) -> rand (Park-Miller via stdlib fn13)
F_RNG = fn("fn1.1", """
>10 <10 10 get dup 0 eq ?@fix j@go
@fix drp 12345
@go cl13.1 dup >11 <10 10 <11 lset drp <11 ret
""")

# fn2.1 persp(z) -> 24000 / (z + 80)
F_PERSP = fn("fn2.1", "80 + 24000 swp / ret")

# fn3.2 projx(x, persp) -> 480 + x*persp/10000
F_PROJX = fn("fn3.2", ">11 >10 <10 <11 * 10000 / 480 + ret")

# fn4.2 projy(y, persp) -> 205 + 330*persp/300 - y*persp/10000
F_PROJY = fn("fn4.2", ">11 >10 205 330 <11 * 300 / + <10 <11 * 10000 / - ret")

# fn5.6 emit_rect(d, x, y, w, h, c)
F_RECT = fn("fn5.6", """
>15 >14 >13 >12 >11 >10
<10 1 psh <11 psh <12 psh <13 psh <14 psh <15 psh drp 0 ret
""")

# fn6.5 emit_circ(d, x, y, r, c)
F_CIRC = fn("fn6.5", """
>15 >14 >13 >12 >11
<11 2 psh <12 psh <13 psh <14 psh <15 psh drp 0 ret
""")

# fn7.7 emit_line(d, x1, y1, x2, y2, c, w)
F_LINE = fn("fn7.7", """
>15 >14 >13 >12 >11 >10 >9
<9 3 psh <10 psh <11 psh <12 psh <13 psh <14 psh <15 psh drp 0 ret
""")

# fn8.6 emit_glyph(d, chr, x, y, size, c)
F_GLYPH = fn("fn8.6", """
>15 >14 >13 >12 >11 >10
<10 4 psh <11 psh <12 psh <13 psh <14 psh <15 psh drp 0 ret
""")

# fn9.6 emit_number(d, value, x, y, size, c): decimal, no leading
# zeros except a lone 0. Locals: r8 started, r7 pow10, r6 cursor x,
# r9 digit.
F_NUM = fn("fn9.6", """
>15 >14 >13 >12 >11 >10
0 >8 100000 >7 <12 >6
@loop 0 <7 lt ?@body j@end
@body <11 <7 / 10 mod >9
0 <9 lt ?@show <8 1 eq ?@show <7 1 eq ?@show j@next
@show 1 >8 <10 <9 48 + <6 <13 <14 <15 cl8.6 drp <6 <14 6 * 10 / + >6
@next <7 10 / >7 j@loop
@end 0 ret
""")

# fn20.1 reset(state)
F_RESET = fn("fn20.1", f"""
>10
<10 {BEST} get >12
0 >11
@zloop <11 {STATE_N} lt ?@zb j@zdone
@zb <10 <11 0 lset drp <11 1 + >11 j@zloop
@zdone
<10 {BEST} <12 lset drp
<10 {PY} 2500 lset drp
<10 {LIVES} 3 lset drp
<10 {PHASE} 1 lset drp
<10 {SPAWNT} 24 lset drp
<10 {STAGE} 1 lset drp
<10 {STAGET} 150 lset drp
<10 {RNG} get >11
<11 0 eq ?@seed j@store
@seed 987654321 >11
@store <10 {RNG} <11 lset drp
0 ret
""")


def text(x, y, size, c, s, d="<11"):
    """Build-time helper: emit one glyph call per character."""
    adv = size * 6 // 10 + 2
    return "\n".join(
        f"{d} {ord(ch)} {x + i * adv} {y} {size} {c} cl8.6 drp"
        for i, ch in enumerate(s))


# fn21.2 draw_background(state, d)
# Theme by stage: r5 = sky band, r6 = sun/horizon, r7 = grid color.
F_BG = fn("fn21.2", f"""
>11 >10
4 >5 9 >6 6 >7
<10 {STAGE} get 1 - 4 mod >12
<12 1 eq ?@th1 <12 2 eq ?@th2 <12 3 eq ?@th3 j@thd
@th1 3 >5 14 >6 12 >7 j@thd
@th2 8 >5 15 >6 7 >7 j@thd
@th3 4 >5 10 >6 9 >7
@thd
<11 0 0 960 540 0 cl5.6 drp
<11 0 0 960 120 3 cl5.6 drp
<11 0 120 960 62 <5 cl5.6 drp
<11 0 196 960 9 <6 cl5.6 drp
0 >12
@sloop <12 30 lt ?@sb j@sdone
@sb <12 373 * 960 mod >13 <12 197 * 180 mod 6 + >14
<12 <10 {FRAME} get 40 / + 5 mod 0 eq ?@sskip
<11 <13 <14 3 3 1 cl5.6 drp
@sskip <12 1 + >12 j@sloop
@sdone
<11 480 200 92 <6 cl6.5 drp
<11 388 176 184 5 3 cl5.6 drp
<11 388 189 184 6 4 cl5.6 drp
<11 388 202 184 8 4 cl5.6 drp
0 >12
@mloop <12 6 lt ?@mb j@mdone
@mb <12 170 * 30 - >13 <12 53 * 34 mod 16 + >14
<11 <13 205 <14 - 200 <14 2 cl5.6 drp
<12 1 + >12 j@mloop
@mdone
<11 0 205 960 335 5 cl5.6 drp
-12000 >12
@lloop <12 12000 le ?@lb j@ldone
@lb <12 22 cl3.2 >13 <12 272 cl3.2 >14
<11 <13 229 <14 504 <7 2 cl7.7 drp
<12 3000 + >12 j@lloop
@ldone
0 >12
@tloop <12 7 lt ?@tb j@tdone
@tb <12 140 * <10 {SCROLL} get + 980 mod >13
990 <13 - >13 <13 cl2.1 >14
0 <14 cl4.2 >15 13000 <14 * 10000 / >13
<11 480 <13 - <15 480 <13 + <15 <7 2 cl7.7 drp
<12 1 + >12 j@tloop
@tdone
0 ret
""")

# fn24.2 draw_hud(state, d)
F_HUD = fn("fn24.2", f"""
>11 >10
{text(16, 8, 15, 1, "SCORE")}
<11 <10 {SCORE} get 130 8 15 1 cl9.6 drp
{text(664, 8, 15, 6, "HI")}
<11 <10 {BEST} get 706 8 15 6 cl9.6 drp
{text(372, 8, 15, 9, "STAGE")}
<11 <10 {STAGE} get 458 8 15 9 cl9.6 drp
<10 {PUPT} get 0 eq ?@ntw j@tw
@tw {text(16, 34, 13, 14, "TWIN")}
<11 <10 {PUPT} get 60 / 72 34 13 14 cl9.6 drp
@ntw
<10 {BOSSHP} get 0 eq ?@nbar j@bar
@bar {text(226, 28, 13, 15, "BOSS")}
<11 282 30 396 9 8 cl5.6 drp
<11 282 30 <10 {BOSSHP} get 396 * <10 {BOSSMAX} get / 9 15 cl5.6 drp
@nbar
0 >12
@lloop <12 <10 {LIVES} get lt ?@lb j@ldone
@lb <12 26 * 30 + >13 <11 <13 516 8 10 cl6.5 drp
<12 1 + >12 j@lloop
@ldone
0 ret
""")


# fn22.2 draw_world(state, d): enemies, bullets, particles, player
F_WORLD = fn("fn22.2", f"""
>11 >10
0 >12
@eloop <12 14 lt ?@eb j@edone
@eb <12 8 * {EB} + >13
<10 <13 get 0 eq ?@enext
<10 <13 4 + get cl2.1 >14
<10 <13 2 + get <14 cl3.2 >15
<10 <13 3 + get <14 cl4.2 >8
90 <14 * 100 / >9 <9 3 lt ?@rfix j@rok
@rfix 3 >9
@rok <10 <13 1 + get >7
<7 1 eq ?@t1 <7 2 eq ?@t2 <7 5 eq ?@t5 <7 3 eq ?@t3 j@t4
@t1 <11 <15 <8 <9 7 cl6.5 drp <11 <15 <8 <9 2 / 8 cl6.5 drp j@enext
@t2 <11 <15 <8 <9 9 cl6.5 drp <11 <15 <8 <9 2 / 15 cl6.5 drp j@enext
@t5 <11 <15 <8 <9 10 cl6.5 drp <11 <15 <8 <9 2 / 8 cl6.5 drp j@enext
@t3 <11 <15 <9 5 / - <8 <9 - <9 5 / 2 * <9 11 cl5.6 drp
<11 <15 <8 <9 - <9 4 * 5 / 12 cl6.5 drp j@enext
@t4 <11 <15 <8 <9 3 / - <9 3 * 4 / 13 cl6.5 drp
@enext <12 1 + >12 j@eloop
@edone
<10 {BOSSHP} get 0 eq ?@nboss j@bossd
@bossd
<10 {BOSSZ} get cl2.1 >14
<10 {BOSSX} get <14 cl3.2 >15
<10 {BOSSY} get <14 cl4.2 >8
90 <14 * 100 / >9 <9 12 lt ?@bfix j@bok
@bfix 12 >9
@bok
<11 1 <15 <9 - <8 <9 - <9 2 * <9 2 * cl29.6 drp
<11 <15 <9 - <8 <9 2 / 8 cl6.5 drp
<11 <15 <9 + <8 <9 2 / 8 cl6.5 drp
@nboss
<10 {IACT} get 0 eq ?@nitem j@itemd
@itemd
<10 {IZ} get cl2.1 >14
<10 {IX} get <14 cl3.2 >15
<10 {IY} get <14 cl4.2 >8
90 <14 * 100 / >9 <9 4 lt ?@ifix j@iok
@ifix 4 >9
@iok
<11 <15 <8 <9 14 cl6.5 drp
<11 <15 <8 <9 2 / 1 cl6.5 drp
@nitem
0 >12
@xloop <12 10 lt ?@xb j@xdone
@xb <12 4 * {XB} + >13
<10 <13 get 0 eq ?@xnext
<10 <13 3 + get cl2.1 >14
<10 <13 1 + get <14 cl3.2 >15
<10 <13 2 + get <14 cl4.2 >8
<11 <15 <8 9 8 cl6.5 drp <11 <15 <8 5 7 cl6.5 drp
@xnext <12 1 + >12 j@xloop
@xdone
0 >12
@bloop <12 10 lt ?@bb j@bdone
@bb <12 4 * {BB} + >13
<10 <13 get 0 eq ?@bnext
<10 <13 3 + get cl2.1 >14
<10 <13 1 + get <14 cl3.2 >15
<10 <13 2 + get <14 cl4.2 >8
<11 <15 <8 3 14 cl6.5 drp
@bnext <12 1 + >12 j@bloop
@bdone
0 >12
@ploop <12 12 lt ?@pb j@pdone
@pb <12 5 * {PB} + >13
<10 <13 get 0 eq ?@pnext
<11 <10 <13 1 + get <10 <13 2 + get 5 5 <10 <13 4 + get cl5.6 drp
@pnext <12 1 + >12 j@ploop
@pdone
<10 {PHASE} get 2 eq ?@nodraw
0 <10 {INVULN} get lt ?@chkblink j@drawp
@chkblink <10 {FRAME} get 8 mod 4 lt ?@nodraw
@drawp 218 >14
<10 {PX} get <14 cl3.2 >15
<10 {PY} get <14 cl4.2 >8
<11 <15 <8 26 + 7 <10 {FRAME} get 6 mod 2 * + 9 cl6.5 drp
<11 <15 34 - <8 2 + 68 8 7 cl5.6 drp
<11 <15 <8 20 10 cl6.5 drp
<11 <15 <8 6 - 8 1 cl6.5 drp
@nodraw
0 ret
""")

# fn25.1 damage(state)
F_DAMAGE = fn("fn25.1", f"""
>10
0 <10 {INVULN} get lt ?@out
<10 {LIVES} <10 {LIVES} get 1 - lset drp
<10 {INVULN} 200 lset drp
<10 {SFX} 3 lset drp
<10 {SHAKE} 20 lset drp
<10 {LIVES} get 0 lt ?@dead j@out
@dead <10 {PHASE} 2 lset drp <10 {SFX} 4 lset drp
<10 {SCORE} get <10 {BEST} get cl11.2 >11 <10 {BEST} <11 lset drp
@out 0 ret
""")

# fn26.4 burst(state, x, y, z): explosion particles at projected pos
F_BURST = fn("fn26.4", f"""
>13 >12 >11 >10
<13 cl2.1 >14
<11 <14 cl3.2 >15
<12 <14 cl4.2 >8
0 >7
@loop <7 6 lt ?@body j@done
@body 0 >6
@floop <6 12 lt ?@fb j@fskip
@fb <6 5 * {PB} + >9 <10 <9 get 0 eq ?@found j@fnext
@fnext <6 1 + >6 j@floop
@found
<10 <9 1 lset drp
<10 <9 1 + <15 <10 cl1.1 41 mod 20 - + lset drp
<10 <9 2 + <8 <10 cl1.1 41 mod 20 - + lset drp
<10 <9 3 + <10 cl1.1 20 mod 28 + lset drp
<10 <9 4 + <7 3 mod 7 + lset drp
@fskip <7 1 + >7 j@loop
@done 0 ret
""")


# fn29.6 emit_image(d, asset_id, x, y, w, h): draw command 5.
# The shim resolves asset_id via its own manifest (id -> URL) and
# preloads it; a missing/unloaded asset falls back to vector art
# in the shim, so the game never depends on the asset existing.
F_IMAGE = fn("fn29.6", """
>15 >14 >13 >12 >11 >10
<10 5 psh <11 psh <12 psh <13 psh <14 psh <15 psh drp 0 ret
""")

# fn28.4 spawn_ebullet(state, x, y, z): find a free enemy-bullet slot
F_EBULLET = fn("fn28.4", f"""
>13 >12 >11 >10
0 >14
@loop <14 10 lt ?@fb j@done
@fb <14 4 * {XB} + >15 <10 <15 get 0 eq ?@found j@next
@next <14 1 + >14 j@loop
@found
<10 <15 1 lset drp
<10 <15 1 + <11 lset drp
<10 <15 2 + <12 lset drp
<10 <15 3 + <13 lset drp
@done 0 ret
""")


# fn23.2 update(state, input): all gameplay simulation for one tick (60 Hz)
F_UPDATE = fn("fn23.2", f"""
>11 >10
<10 {SCROLL} <10 {SCROLL} get 5 + 980 mod lset drp
0 <10 {CD} get lt ?@cd1 j@cd2
@cd1 <10 {CD} <10 {CD} get 1 - lset drp
@cd2 0 <10 {INVULN} get lt ?@iv1 j@iv2
@iv1 <10 {INVULN} <10 {INVULN} get 1 - lset drp
@iv2 0 <10 {SHAKE} get lt ?@sh1 j@sh2
@sh1 <10 {SHAKE} <10 {SHAKE} get 1 - lset drp
@sh2 0 <10 {PUPT} get lt ?@pp1 j@pp2
@pp1 <10 {PUPT} <10 {PUPT} get 1 - lset drp
@pp2 0 <10 {STAGET} get lt ?@tg1 j@tg2
@tg1 <10 {STAGET} <10 {STAGET} get 1 - lset drp
@tg2
<11 1 band 0 ne ?@ml j@nm1
@ml <10 {PX} <10 {PX} get 130 - lset drp
@nm1 <11 2 band 0 ne ?@mr j@nm2
@mr <10 {PX} <10 {PX} get 130 + lset drp
@nm2 <10 {PX} <10 {PX} get -9200 9200 cl12.3 lset drp
<11 4 band 0 ne ?@mu j@nm3
@mu <10 {PY} <10 {PY} get 100 + lset drp
@nm3 <11 8 band 0 ne ?@md j@nm4
@md <10 {PY} <10 {PY} get 100 - lset drp
@nm4 <10 {PY} <10 {PY} get 0 6800 cl12.3 lset drp
<11 16 band 0 ne ?@fchk j@nf
@fchk <10 {CD} get 0 eq ?@fire j@nf
@fire 0 >12
@floop <12 10 lt ?@fb j@nf
@fb <12 4 * {BB} + >13 <10 <13 get 0 eq ?@ffound j@fnext
@fnext <12 1 + >12 j@floop
@ffound
<10 {PUPT} get 0 eq ?@one j@twin
@one 0 >14 j@sp1
@twin -350 >14
@sp1
<10 <13 1 lset drp
<10 <13 1 + <10 {PX} get <14 + lset drp
<10 <13 2 + <10 {PY} get lset drp
<10 <13 3 + 50 lset drp
<10 {PUPT} get 0 eq ?@fdone j@twin2
@twin2 0 >12
@tloop <12 10 lt ?@tb j@fdone
@tb <12 4 * {BB} + >13 <10 <13 get 0 eq ?@tfound j@tnext
@tnext <12 1 + >12 j@tloop
@tfound
<10 <13 1 lset drp
<10 <13 1 + <10 {PX} get 350 + lset drp
<10 <13 2 + <10 {PY} get lset drp
<10 <13 3 + 50 lset drp
@fdone
<10 {CD} 12 lset drp
<10 {SFX} 1 lset drp
@nf
<10 {SPAWNT} <10 {SPAWNT} get 1 - lset drp
<10 {BOSSMAX} get 0 eq ?@spchk j@nspawn
@spchk <10 {SPAWNT} get 0 le ?@spawn j@nspawn
@spawn 0 >12
@sloop <12 14 lt ?@sb j@sreset
@sb <12 8 * {EB} + >13 <10 <13 get 0 eq ?@sfound j@snext
@snext <12 1 + >12 j@sloop
@sfound
<10 cl1.1 100 mod >14
<14 35 lt ?@ty1 <14 55 lt ?@ty2 <14 70 lt ?@ty5 <14 85 lt ?@ty3 j@ty4
@ty1 1 >15 j@tydone
@ty2 2 >15 j@tydone
@ty5 5 >15 j@tydone
@ty3 3 >15 j@tydone
@ty4 4 >15
@tydone
<10 <13 1 lset drp
<10 <13 1 + <15 lset drp
<10 <13 2 + <10 cl1.1 17000 mod 8500 - lset drp
<10 <13 4 + 1000 lset drp
<10 <13 6 + <10 cl1.1 120 mod 80 + lset drp
<15 1 eq ?@yy1 <15 2 eq ?@yy2 <15 5 eq ?@yy5 j@yyo
@yy1 <10 <13 3 + <10 cl1.1 4200 mod 1800 + lset drp
<10 <13 5 + 1 <10 {STAGE} get 6 / + lset drp <10 <13 7 + <10 cl1.1 46 mod 23 - lset drp j@ydone
@yy2 <10 <13 3 + <10 cl1.1 3800 mod 1200 + lset drp
<10 <13 5 + 1 <10 {STAGE} get 6 / + lset drp <10 <13 7 + 0 lset drp j@ydone
@yy5 <10 <13 3 + <10 cl1.1 4000 mod 2000 + lset drp
<10 <13 5 + 2 <10 {STAGE} get 6 / + lset drp <10 <13 7 + <10 cl1.1 46 mod 23 - lset drp j@ydone
@yyo <10 <13 3 + 0 lset drp
<10 <13 5 + 999 lset drp <10 <13 7 + 0 lset drp
@ydone
@sreset
<10 {SPAWNT} 92 <10 {STAGE} get 4 * - 34 cl11.2 <10 cl1.1 20 mod + lset drp
@nspawn
""" + f"""
0 >12
@eloop <12 14 lt ?@eb j@edone
@eb <12 8 * {EB} + >13
<10 <13 get 0 eq ?@enext
<10 <13 1 + get >7
<7 1 eq ?@s1 <7 2 eq ?@s2 <7 5 eq ?@s5 j@s3
@s1 3 <10 {STAGE} get 2 / + >14 j@sm
@s2 6 <10 {STAGE} get 2 / + >14 j@sm
@s5 4 <10 {STAGE} get 2 / + >14 j@sm
@s3 5 >14
@sm <10 <13 4 + <10 <13 4 + get <14 - lset drp
<10 <13 4 + get 8 lt ?@ekill j@econt
@ekill <10 <13 0 lset drp j@enext
@econt
<7 1 eq ?@xm <7 5 eq ?@xm <7 2 eq ?@xc j@xdone
@xm <10 <13 2 + <10 <13 2 + get <10 <13 7 + get + lset drp
8800 <10 <13 2 + get lt ?@xb1 j@xb2
@xb1 <10 <13 7 + 0 <10 <13 7 + get - lset drp j@xdone
@xb2 <10 <13 2 + get -8800 lt ?@xb3 j@xdone
@xb3 <10 <13 7 + 0 <10 <13 7 + get - lset drp j@xdone
@xc <10 <13 2 + get <10 {PX} get lt ?@xcl j@xcr
@xcl <10 <13 2 + <10 <13 2 + get 7 + lset drp j@xdone
@xcr <10 <13 2 + <10 <13 2 + get 7 - lset drp
@xdone
<7 5 eq ?@yw j@ydone2
@yw <10 <13 6 + <10 <13 6 + get 1 + lset drp
<10 <13 3 + <10 <13 6 + get 15 * 3600 mod 1200 + lset drp
@ydone2
<7 1 eq ?@shoot <7 2 eq ?@shoot j@sdone
@shoot <10 <13 6 + <10 <13 6 + get 1 - lset drp
<10 <13 6 + get 0 le ?@tryfire j@sdone
@tryfire 150 <10 <13 4 + get lt ?@zok j@sdone
@zok <10 <13 4 + get 850 lt ?@fire2 j@sdone
@fire2 0 >6
@xloop <6 10 lt ?@xb j@treset
@xb <6 4 * {XB} + >9 <10 <9 get 0 eq ?@xfound j@xnext
@xnext <6 1 + >6 j@xloop
@xfound
<10 <9 1 lset drp
<10 <9 1 + <10 <13 2 + get lset drp
<10 <9 2 + <10 <13 3 + get lset drp
<10 <9 3 + <10 <13 4 + get 15 - lset drp
@treset <10 <13 6 + <10 cl1.1 160 mod 180 + <10 {STAGE} get 8 * - 80 cl11.2 lset drp
@sdone
<10 <13 4 + get 48 lt ?@cc1 j@enext
@cc1 <10 <13 2 + get <10 {PX} get - cl14.1 1150 lt ?@cc2 j@enext
@cc2 <10 <13 3 + get <10 {PY} get - cl14.1 1150 lt ?@cc3 j@enext
@cc3 <10 <13 0 lset drp
<10 <10 <13 2 + get <10 <13 3 + get <10 <13 4 + get cl26.4 drp
<10 cl25.1 drp
@enext <12 1 + >12 j@eloop
@edone
<10 {BOSSMAX} get 0 eq ?@nbossu j@bossu
@bossu
<10 {BOSST} <10 {BOSST} get 1 + lset drp
300 <10 {BOSSZ} get lt ?@bzapp j@bzok
@bzapp <10 {BOSSZ} <10 {BOSSZ} get 3 - lset drp
@bzok
<10 {BOSST} get 11 * 14400 mod >6
<6 7200 lt ?@bxl j@bxr
@bxl <10 {BOSSX} <6 3600 - lset drp j@bxd
@bxr <10 {BOSSX} 10800 <6 - lset drp
@bxd
<10 {BOSST} get 9 * 2800 mod >6
<6 1400 lt ?@byl j@byr
@byl <10 {BOSSY} <6 2800 + lset drp j@byd
@byr <10 {BOSSY} 5600 <6 - lset drp
@byd
<10 {BOSST} get 55 mod 0 eq ?@bfire j@nbossu
@bfire <10 {BOSSZ} get 450 lt ?@bf2 j@nbossu
@bf2
<10 <10 {BOSSX} get 1600 - <10 {BOSSY} get <10 {BOSSZ} get 15 - cl28.4 drp
<10 <10 {BOSSX} get <10 {BOSSY} get 300 - <10 {BOSSZ} get 15 - cl28.4 drp
<10 <10 {BOSSX} get 1600 + <10 {BOSSY} get <10 {BOSSZ} get 15 - cl28.4 drp
@nbossu
0 >12
@bloop <12 10 lt ?@bb j@bdone
@bb <12 4 * {BB} + >13
<10 <13 get 0 eq ?@bnext
<10 <13 3 + <10 <13 3 + get 15 + lset drp
1000 <10 <13 3 + get lt ?@bk j@bhit
@bk <10 <13 0 lset drp j@bnext
@bhit 0 >6
@hloop <6 14 lt ?@hb j@bboss
@hb <6 8 * {EB} + >9
<10 <9 get 0 eq ?@hnext
<10 <9 1 + get >7 <7 3 eq ?@hnext <7 4 eq ?@hnext
<10 <13 3 + get <10 <9 4 + get - cl14.1 36 lt ?@hh1 j@hnext
@hh1 <10 <13 1 + get <10 <9 2 + get - cl14.1 1050 lt ?@hh2 j@hnext
@hh2 <10 <13 2 + get <10 <9 3 + get - cl14.1 1050 lt ?@hit j@hnext
@hit <7 5 eq ?@sv5 j@sv1
@sv5 200 >5 j@svd
@sv1 100 >5
@svd
<10 <9 5 + <10 <9 5 + get 1 - lset drp
<10 <13 0 lset drp
<10 <9 5 + get 0 le ?@kill j@bnext
@kill
<10 <9 0 lset drp
<10 {SCORE} <10 {SCORE} get <5 + lset drp
<10 {KILLS} <10 {KILLS} get 1 + lset drp
<10 {SKILLS} <10 {SKILLS} get 1 + lset drp
<10 {SFX} 2 lset drp
<10 <10 <9 2 + get <10 <9 3 + get <10 <9 4 + get cl26.4 drp
<10 {IACT} get 0 eq ?@drop j@adv
@drop <10 cl1.1 100 mod 12 lt ?@mkitem j@adv
@mkitem
<10 {IACT} 1 lset drp
<10 {IX} <10 <9 2 + get lset drp
<10 {IY} <10 <9 3 + get lset drp
<10 {IZ} <10 <9 4 + get lset drp
@adv
<10 {BOSSMAX} get 0 eq ?@adv2 j@bnext
@adv2 <10 {SKILLS} get 20 lt ?@bnext j@up
@up
<10 {STAGE} <10 {STAGE} get 1 + lset drp
<10 {SKILLS} 0 lset drp
<10 {STAGET} 150 lset drp
<10 {SFX} 6 lset drp
<10 {WAVE} <10 {STAGE} get 1 - 8 cl10.2 lset drp
<10 {STAGE} get 3 mod 0 eq ?@bossup j@bnext
@bossup
<10 {BOSSMAX} 24 <10 {STAGE} get 4 * + lset drp
<10 {BOSSHP} <10 {BOSSMAX} get lset drp
<10 {BOSSX} 0 lset drp
<10 {BOSSY} 3500 lset drp
<10 {BOSSZ} 1000 lset drp
<10 {BOSST} 0 lset drp
<10 {STAGET} 220 lset drp
j@bnext
@bboss
<10 {BOSSHP} get 0 eq ?@bnext j@bb2
@bb2
<10 <13 3 + get <10 {BOSSZ} get - cl14.1 45 lt ?@bb3 j@bnext
@bb3 <10 <13 1 + get <10 {BOSSX} get - cl14.1 2600 lt ?@bb4 j@bnext
@bb4 <10 <13 2 + get <10 {BOSSY} get - cl14.1 1700 lt ?@bhit2 j@bnext
@bhit2
<10 <13 0 lset drp
<10 {BOSSHP} <10 {BOSSHP} get 1 - lset drp
<10 {SFX} 2 lset drp
<10 <10 <13 1 + get <10 <13 2 + get <10 <13 3 + get cl26.4 drp
<10 {BOSSHP} get 0 le ?@bdie j@bnext
@bdie
<10 {SCORE} <10 {SCORE} get 1000 <10 {STAGE} get 250 * + + lset drp
<10 {KILLS} <10 {KILLS} get 1 + lset drp
<10 <10 {BOSSX} get <10 {BOSSY} get <10 {BOSSZ} get cl26.4 drp
<10 <10 {BOSSX} get <10 {BOSSY} get <10 {BOSSZ} get cl26.4 drp
<10 {SFX} 6 lset drp
<10 {SHAKE} 24 lset drp
<10 {BOSSMAX} 0 lset drp
<10 {STAGE} <10 {STAGE} get 1 + lset drp
<10 {SKILLS} 0 lset drp
<10 {STAGET} 150 lset drp
<10 {WAVE} <10 {STAGE} get 1 - 8 cl10.2 lset drp
<10 {IACT} get 0 eq ?@bdrop j@bnext
@bdrop
<10 {IACT} 1 lset drp
<10 {IX} <10 {BOSSX} get lset drp
<10 {IY} <10 {BOSSY} get lset drp
<10 {IZ} <10 {BOSSZ} get lset drp
j@bnext
@hnext <6 1 + >6 j@hloop
@bnext <12 1 + >12 j@bloop
@bdone
0 >12
@uloop <12 10 lt ?@ub j@udone
@ub <12 4 * {XB} + >13
<10 <13 get 0 eq ?@unext
<10 <13 3 + <10 <13 3 + get 8 - lset drp
<10 <13 3 + get 5 lt ?@uoff j@uzone
@uzone <10 <13 3 + get 45 le ?@uhit j@unext
@uhit <10 <13 1 + get <10 {PX} get - cl14.1 1000 lt ?@uh1 j@unext
@uh1 <10 <13 2 + get <10 {PY} get - cl14.1 1000 lt ?@uh2 j@unext
@uh2 <10 cl25.1 drp
@uoff <10 <13 0 lset drp
@unext <12 1 + >12 j@uloop
@udone
<10 {IACT} get 0 eq ?@nitemu j@itemu
@itemu
<10 {IZ} <10 {IZ} get 5 - lset drp
<10 {IZ} get 8 lt ?@imiss j@ipick
@imiss <10 {IACT} 0 lset drp j@nitemu
@ipick <10 {IZ} get 60 lt ?@ip2 j@nitemu
@ip2 <10 {IX} get <10 {PX} get - cl14.1 1300 lt ?@ip3 j@nitemu
@ip3 <10 {IY} get <10 {PY} get - cl14.1 1300 lt ?@iget j@nitemu
@iget
<10 {IACT} 0 lset drp
<10 {PUPT} 900 lset drp
<10 {SFX} 5 lset drp
<10 {SCORE} <10 {SCORE} get 50 + lset drp
@nitemu
0 >12
@ploop <12 12 lt ?@pb j@pdone
@pb <12 5 * {PB} + >13
<10 <13 get 0 eq ?@pnext
<10 <13 3 + <10 <13 3 + get 1 - lset drp
<10 <13 3 + get 0 le ?@pkill j@pcont
@pkill <10 <13 0 lset drp j@pnext
@pcont
<10 <13 2 + <10 <13 2 + get 2 + lset drp
<10 <13 1 + <10 <13 1 + get <12 3 mod 1 - 2 * + lset drp
@pnext <12 1 + >12 j@ploop
@pdone
0 ret
""")


MAIN = f"""
7 20 cap0 val >0
<0 0 get >1
<0 1 get >2
<1 {SFX} 0 lset drp
<1 {FRAME} <1 {FRAME} get 1 + lset drp
lst >3
<1 <3 cl21.2 drp
<1 {PHASE} get 0 eq ?@title
<1 {PHASE} get 1 eq ?@play
j@over
@title
<1 <3 cl22.2 drp
{text(310, 110, 54, 10, "NX HARRIER", d="<3")}
{text(428, 196, 20, 9, "MODERN", d="<3")}
{text(404, 356, 15, 6, "HI", d="<3")}
<3 <1 {BEST} get 448 356 15 6 cl9.6 drp
{text(352, 420, 13, 6, "ARROWS MOVE - SPACE SHOT", d="<3")}
<1 {SCROLL} <1 {SCROLL} get 2 + 980 mod lset drp
<2 32 band 0 ne ?@start j@prompt1
@start <1 cl20.1 drp j@fin
@prompt1 <1 {FRAME} get 80 / 2 mod 0 eq ?@blink j@fin
@blink {text(414, 300, 18, 1, "PRESS ENTER", d="<3")}
j@fin
@play
<1 <2 cl23.2 drp
<1 <3 cl22.2 drp
<1 <3 cl24.2 drp
<1 {STAGET} get 0 eq ?@fin j@banner
@banner <1 {BOSSMAX} get 0 eq ?@bstage j@bwarn
@bstage {text(372, 226, 30, 1, "STAGE", d="<3")}
<3 <1 {STAGE} get 528 226 30 1 cl9.6 drp
j@fin
@bwarn <1 {FRAME} get 10 / 2 mod 0 eq ?@bwon j@fin
@bwon {text(352, 226, 30, 15, "WARNING", d="<3")}
j@fin
@over
<1 <3 cl22.2 drp
{text(354, 140, 44, 15, "GAME OVER", d="<3")}
{text(368, 226, 18, 1, "SCORE", d="<3")}
<3 <1 {SCORE} get 480 226 18 1 cl9.6 drp
{text(368, 280, 18, 6, "STAGE", d="<3")}
<3 <1 {STAGE} get 480 280 18 6 cl9.6 drp
<2 32 band 0 ne ?@totitle j@prompt2
@totitle <1 {PHASE} 0 lset drp j@fin
@prompt2 <1 {FRAME} get 80 / 2 mod 0 eq ?@blink2 j@fin
@blink2 {text(414, 300, 18, 1, "PRESS ENTER", d="<3")}
@fin
<3 ret
"""

_GAME_SECTIONS = [
    F_RNG, F_PERSP, F_PROJX, F_PROJY, F_RECT, F_CIRC, F_LINE,
    F_GLYPH, F_NUM, F_RESET, F_BG, F_WORLD, F_DAMAGE, F_BURST,
    F_UPDATE, F_HUD, F_EBULLET, F_IMAGE,
]


def _section_fid(section):
    return int(section[0][2:].split(".")[0])


# The game owns fn20+ (fn20 reset, fn21 background, fn22 world...).
# In the JS runtime a later section silently replaces an earlier
# one with the same id, so a stdlib section whose id collides
# with a game function must never be appended — this broke the
# game when the stdlib grew to fn20+ (found in Round 22). Only
# the stdlib sections the game actually calls (fn10..fn18)
# survive this filter today.
_GAME_FIDS = {_section_fid(sec) for sec in _GAME_SECTIONS}
SECTIONS = _GAME_SECTIONS + [
    sec for sec in STDLIB_SECTIONS
    if _section_fid(sec) not in _GAME_FIDS
]


def build() -> str:
    main_items = assemble(MAIN.replace("\n", " ")).split()
    items = main_items + [tok for sec in SECTIONS for tok in sec]
    return with_checksum("s1 " + " ".join(items))


if __name__ == "__main__":
    source = build()
    with open(os.path.join(HERE, "harrier.nxs"), "w", encoding="utf-8") as f:
        f.write(source + "\n")
    print(f"harrier source: {len(source)} chars")
