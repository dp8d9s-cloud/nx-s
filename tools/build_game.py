"""Tic-tac-toe for the NX-S site: board state is one u64 in base 3
(digit per cell: 0 empty, 1 player, 2 CPU), carried in the URL.
Functions fn2..fn7 are built with a small local label assembler;
main-flow segments use build_site's global @labels (prefix g_).
"""
from nxasm import assemble_items


def asm_fn(header, lines):
    return [header] + assemble_items(lines)


_LINES = [0, 1, 2, 3, 4, 5, 6, 7, 8, 0, 3, 6, 1, 4, 7, 2, 5, 8, 0, 4, 8, 2, 4, 6]

GAME_FUNCTIONS = [
    ("fn2", asm_fn("fn2.1", [  # pow3(i)
        ">5", "1",
        "@loop", "<5", "0", "eq", "?@done",
        "3", "*",
        "<5", "1", "-", ">5",
        "j@loop",
        "@done", "ret",
    ])),
    ("fn3", asm_fn("fn3.2", [  # digit_get(s, i)
        ">6", ">5",
        "@loop", "<6", "0", "eq", "?@done",
        "<5", "3", "/", ">5",
        "<6", "1", "-", ">6",
        "j@loop",
        "@done", "<5", "3", "mod", "ret",
    ])),
    ("fn4", asm_fn("fn4.3", [  # digit_set(s, i, v)
        ">9", ">6", ">5",
        "<5", "<6", "cl3.2",
        "<9", "swp", "-",
        "<6", "cl2.1",
        "*",
        "<5", "+",
        "ret",
    ])),
    ("fn5", asm_fn("fn5.1", [  # winner(s) -> 0/1/2
        ">5",
        "lst",
        *[x for n in _LINES for x in (str(n), "psh")],
        ">10",
        "0", ">11",
        "@loop", "<11", "8", "lt", "?@body",
        "0", "ret",
        "@body",
        "<11", "3", "*", ">12",
        "<10", "<12", "get", ">13",
        "<10", "<12", "1", "+", "get", ">14",
        "<10", "<12", "2", "+", "get", ">15",
        "<5", "<13", "cl3.2", ">6",
        "<6", "0", "eq", "?@next",
        "<5", "<14", "cl3.2", ">7",
        "<6", "<7", "eq", "?@chk3",
        "j@next",
        "@chk3",
        "<5", "<15", "cl3.2", ">7",
        "<6", "<7", "eq", "?@win",
        "j@next",
        "@win", "<6", "ret",
        "@next", "<11", "1", "+", ">11",
        "j@loop",
    ])),
    ("fn6", asm_fn("fn6.1", [  # cpu(s) -> move index or 99
        ">5",
        "0", ">11",
        "@l1", "<11", "9", "lt", "?@b1",
        "j@p2",
        "@b1", "<5", "<11", "cl3.2", "0", "eq", "?@t1",
        "j@n1",
        "@t1", "<5", "<11", "2", "cl4.3", ">12",
        "<12", "cl5.1", "2", "eq", "?@found",
        "j@n1",
        "@n1", "<11", "1", "+", ">11",
        "j@l1",
        "@p2", "0", ">11",
        "@l2", "<11", "9", "lt", "?@b2",
        "j@p3",
        "@b2", "<5", "<11", "cl3.2", "0", "eq", "?@t2",
        "j@n2",
        "@t2", "<5", "<11", "1", "cl4.3", ">12",
        "<12", "cl5.1", "1", "eq", "?@found",
        "j@n2",
        "@n2", "<11", "1", "+", ">11",
        "j@l2",
        "@p3", "<5", "4", "cl3.2", "0", "eq", "?@center",
        "j@p4",
        "@center", "4", "ret",
        "@p4", "0", ">11",
        "@l3", "<11", "9", "lt", "?@b3",
        "99", "ret",
        "@b3", "<5", "<11", "cl3.2", "0", "eq", "?@found",
        "<11", "1", "+", ">11",
        "j@l3",
        "@found", "<11", "ret",
    ])),
    ("fn8", [  # target(room): deterministic 1..100 from the room number
        "fn8.1",
        "911", "*", "3571", "+", "1000003", "mod", "100", "mod", "1", "+",
        "ret",
    ]),
    ("fn7", asm_fn("fn7.1", [  # full(s) -> 1/0
        ">5",
        "0", ">11",
        "0", ">12",
        "@loop", "<12", "9", "lt", "?@body",
        "<11", "9", "eq", "ret",
        "@body", "<5", "<12", "cl3.2", "0", "eq", "?@skip",
        "<11", "1", "+", ">11",
        "@skip", "<12", "1", "+", ">12",
        "j@loop",
    ])),
]


def guess_segments(page, HEAD, NAV, FOOT):
    form_chunks = [
        f'"{HEAD}"', f'"{NAV}"',
        '"<h2>数当てゲーム</h2><div class=\'card\'><p>部屋 "',
        "<5",
        '" — "',
        "<9",
        '"</p><p>予想回数: "',
        "<8",
        '"</p><form action=\'/guess\'><input type=\'hidden\' name=\'room\' value=\'"',
        "<5",
        '"\'><input type=\'hidden\' name=\'t\' value=\'"',
        "<8",
        '"\'><input name=\'g\' inputmode=\'numeric\' placeholder=\'1〜100\'>'
        '<button>予想する</button></form>'
        '<p><a href=\'/guess\'>部屋を変える</a> ／ <a href=\'/\'>Homeへ戻る</a></p></div>"',
        f'"{FOOT}"',
    ]
    return [
        ("u_start", [
            "<0", '"query"', "mget", ">2",
            "<2", '"room"', "has", "?@u_room",
            "200", ">4",
        ] + page([
            f'"{HEAD}"', f'"{NAV}"',
            '"<h2>数当てゲーム</h2><div class=\'card\'><p>部屋番号を決めてください。'
            'その部屋では AI が 1〜100 の数を1つ思い浮かべています。'
            '答えは部屋番号から決まるので、途中で変わることはありません。</p>'
            '<form action=\'/guess\'><input name=\'room\' inputmode=\'numeric\' '
            'placeholder=\'部屋番号\'><button>入室</button></form></div>"',
            f'"{FOOT}"',
        ]) + [
            "j@end",
        ]),
        ("u_room", [
            "<2", '"room"', "mget", "num", ">5",
            "<5", "cl8.1", ">6",
            "<2", '"g"', "has", "?@u_guess",
            "200", ">4",
            "0", ">8",
            '"数を思い浮かべました。1〜100 の予想をどうぞ"', ">9",
            "j@u_form",
        ]),
        ("u_guess", [
            "<2", '"g"', "mget", "num", ">7",
            "<2", '"t"', "has", "?@u_hast",
            "0", ">8",
            "j@u_cmp",
        ]),
        ("u_hast", [
            "<2", '"t"', "mget", "num", ">8",
        ]),
        ("u_cmp", [
            "<8", "1", "+", ">8",
            "<7", "<6", "eq", "?@u_win",
            "<7", "<6", "lt", "?@u_bigger",
            '"もっと小さい数です"', ">9",
            "200", ">4",
            "j@u_form",
        ]),
        ("u_bigger", [
            '"もっと大きい数です"', ">9",
            "200", ">4",
            "j@u_form",
        ]),
        ("u_win", [
            "200", ">4",
        ] + page([
            f'"{HEAD}"', f'"{NAV}"',
            '"<h2>数当てゲーム</h2><div class=\'card\'><p>正解！ 答えは "',
            "<6",
            '" でした。</p><p>"',
            "<8",
            '" 回で当てました。</p>'
            '<p><a href=\'/guess\'>別の部屋で遊ぶ</a> ／ '
            '<a href=\'/\'>Homeへ戻る</a></p></div>"',
            f'"{FOOT}"',
        ]) + [
            "j@end",
        ]),
        ("u_form", page(form_chunks) + ["j@end"]),
    ]


def game_segments(page, HEAD, NAV, FOOT):
    return [
        ("g_start", [
            "<0", '"query"', "mget", ">2",
            "<2", '"s"', "has", "?@g_hass",
            "0", ">5",
            "j@g_afterstate",
        ]),
        ("g_hass", [
            "<2", '"s"', "mget", "num", ">5",
        ]),
        ("g_afterstate", [
            "<2", '"m"', "has", "?@g_hasm",
            "j@g_evaluate",
        ]),
        ("g_hasm", [
            "<2", '"m"', "mget", "num", ">6",
            "<6", "8", "swp", "lt", "?@g_evaluate",
            "<5", "cl5.1", "0", "eq", "?@g_cellcheck",
            "j@g_evaluate",
        ]),
        ("g_cellcheck", [
            "<5", "<6", "cl3.2", "0", "eq", "?@g_apply",
            "j@g_evaluate",
        ]),
        ("g_apply", [
            "<5", "<6", "1", "cl4.3", ">5",
            "<5", "cl5.1", "1", "eq", "?@g_pwin",
            "<5", "cl7.1", "?@g_draw",
            "<5", "cl6.1", ">6",
            "<5", "<6", "2", "cl4.3", ">5",
            "<5", "cl5.1", "2", "eq", "?@g_cwin",
            "<5", "cl7.1", "?@g_draw",
            "j@g_yourturn",
        ]),
        ("g_pwin", ['"あなたの勝ち！"', ">9", "0", ">8", "j@g_render"]),
        ("g_cwin", ['"CPUの勝ち"', ">9", "0", ">8", "j@g_render"]),
        ("g_draw", ['"引き分け"', ">9", "0", ">8", "j@g_render"]),
        ("g_yourturn", ['"あなたの番です"', ">9", "1", ">8", "j@g_render"]),
        ("g_evaluate", [
            "<5", "cl5.1", ">7",
            "<7", "1", "eq", "?@g_pwin",
            "<7", "2", "eq", "?@g_cwin",
            "<5", "cl7.1", "?@g_draw",
            "j@g_yourturn",
        ]),
        ("g_render", [
            "200", ">4",
            "lst", ">12",
            "0", ">10",
        ]),
        ("g_cell_loop", [
            "<10", "9", "lt", "?@g_cell_body",
            "j@g_board_done",
        ]),
        ("g_cell_body", [
            "<5", "<10", "cl3.2", ">11",
            "<11", "1", "eq", "?@g_cell_x",
            "<11", "2", "eq", "?@g_cell_o",
            "<8", "?@g_cell_link",
            "<12", '"<div class=\'cell\'>·</div>"', "psh", ">12",
            "j@g_cell_next",
        ]),
        ("g_cell_x", [
            "<12", '"<div class=\'cell x\'>X</div>"', "psh", ">12",
            "j@g_cell_next",
        ]),
        ("g_cell_o", [
            "<12", '"<div class=\'cell o\'>O</div>"', "psh", ">12",
            "j@g_cell_next",
        ]),
        ("g_cell_link", [
            "<12",
            '"<a class=\'cell\' href=\'/game?s="',
            "<5", "str", "txt", "cat",
            '"&m="', "cat",
            "<10", "str", "txt", "cat",
            '"\'>"', "cat",
            "<10", "1", "+", "str", "txt", "cat",
            '"</a>"', "cat",
            "psh", ">12",
            "j@g_cell_next",
        ]),
        ("g_cell_next", [
            "<10", "1", "+", ">10",
            "j@g_cell_loop",
        ]),
        ("g_board_done", [
            "<12", '""', "join", ">13",
        ] + page([
            f'"{HEAD}"', f'"{NAV}"',
            '"<h2>三目並べ</h2><div class=\'card\'><p>"',
            "<9",
            '"</p><div class=\'board\'>"',
            "<13",
            '"</div><p class=\'sub\'>空きマスの数字を選ぶと、そこに X を置いて CPU が応手します。'
            '盤面の状態は URL の中の数字ひとつ（3進数）で表されています。</p>'
            '<p><a href=\'/game\'>最初から</a> ／ <a href=\'/\'>Homeへ戻る</a></p></div>"',
            f'"{FOOT}"',
        ]) + [
            "j@end",
        ]),
    ]
