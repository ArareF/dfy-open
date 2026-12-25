"""牌桌上的规则（plugins/table/rules.py）：五子棋、黑白棋。"""

import pytest

from plugins.table import rules as games
from plugins.table.rules import BLACK, DRAW, GOMOKU, OTHELLO, WHITE, Illegal, Position


def _othello(stones: dict[str, str], turn: str = BLACK) -> Position:
    """照给的子摆一个黑白棋局面（坐标 → 哪边）。"""
    cells: list = [None] * 64
    for at, side in stones.items():
        x, y = games.where(OTHELLO, at)
        cells[y * 8 + x] = side
    return Position(OTHELLO, tuple(cells), turn)


# ---- 五子棋 ----

def test_gomoku_black_first_and_turns_alternate():
    pos = games.start(GOMOKU)
    assert pos.turn == BLACK and len(pos.cells) == 15 * 15
    pos = games.play(pos, BLACK, "h8")  # 小写、空格都认
    assert (pos.turn, pos.last, pos.last_side) == (WHITE, "H8", BLACK)


def test_gomoku_five_in_a_row_wins_and_says_which():
    pos = games.replay(GOMOKU, ["H8", "H9", "I8", "I9", "J8", "J9", "K8", "K9", "L8"])
    assert (pos.winner, pos.turn) == (BLACK, None)
    assert pos.line == ("H8", "I8", "J8", "K8", "L8")


def test_gomoku_diagonal_and_more_than_five_count():
    diag = games.replay(GOMOKU, ["A1", "A2", "B2", "A3", "C3", "A4", "D4", "A6", "E5"])
    assert diag.winner == BLACK
    over = games.replay(GOMOKU, ["A1", "A15", "B1", "B15", "C1", "C15", "E1", "E15", "F1", "F15", "D1"])
    assert over.winner == BLACK and len(over.line) == 6


@pytest.mark.parametrize("side, at, why", [
    (WHITE, "A1", "轮到黑方"),
    (BLACK, "H8", "已经有子了"),
    (BLACK, "P1", "不是棋盘上的位置"),
    (BLACK, "A16", "不是棋盘上的位置"),
    (BLACK, "", "不是棋盘上的位置"),
    (BLACK, "8H", "不是棋盘上的位置"),
])
def test_gomoku_illegal_moves_say_why(side, at, why):
    pos = games.replay(GOMOKU, ["H8", "H9"])
    with pytest.raises(Illegal, match=why):
        games.play(pos, side, at)


def test_a_finished_game_takes_no_more_moves():
    pos = games.replay(GOMOKU, ["H8", "H9", "I8", "I9", "J8", "J9", "K8", "K9", "L8"])
    with pytest.raises(Illegal, match="下完了"):
        games.play(pos, WHITE, "A1")
    assert games.legal(pos) == []


def test_gomoku_full_board_is_a_draw():
    # 摆成谁也连不成五个的样子：两个一组交替、隔行错开（横、斜最多连两个，竖着一个隔一个），只留 A1
    cells: list = [BLACK if ((i % 15 + 2 * (i // 15)) // 2) % 2 == 0 else WHITE for i in range(15 * 15)]
    cells[0] = None
    after = games.play(Position(GOMOKU, tuple(cells), WHITE), WHITE, "A1")
    assert (after.winner, after.turn) == (DRAW, None)


# ---- 黑白棋 ----

def test_othello_opening_and_legal_moves():
    pos = games.start(OTHELLO)
    assert pos.stones(BLACK) == ["E4", "D5"] and pos.stones(WHITE) == ["D4", "E5"]
    assert games.legal(pos) == ["D3", "C4", "F5", "E6"]


def test_othello_a_move_flips_what_it_flanks():
    pos = games.play(games.start(OTHELLO), BLACK, "D3")
    assert pos.stones(BLACK) == ["D3", "D4", "E4", "D5"] and games.count(pos) == (4, 1)
    assert pos.turn == WHITE and games.legal(pos) == ["C3", "E3", "C5"]


def test_othello_a_move_that_flanks_nothing_is_illegal():
    with pytest.raises(Illegal, match="夹不住"):
        games.play(games.start(OTHELLO), BLACK, "A1")


def test_othello_skips_the_side_with_no_move_then_counts():
    row = {f"{c}8": BLACK for c in "ABCDEF"}
    pos = _othello({"A1": BLACK, "B1": WHITE, "G8": WHITE} | row)
    after = games.play(pos, BLACK, "C1")
    assert (after.turn, after.skipped) == (BLACK, WHITE)  # 白没地方下，还是黑
    done = games.play(after, BLACK, "H8")
    assert (done.turn, done.winner) == (None, BLACK) and games.count(done) == (11, 0)


def test_othello_equal_count_is_a_draw():
    pos = _othello({"A1": BLACK, "B1": WHITE, "H8": WHITE, "H7": WHITE, "H6": WHITE})
    done = games.play(pos, BLACK, "C1")
    assert games.count(done) == (3, 3) and (done.turn, done.winner) == (None, DRAW)


# ---- 给她看的文字 ----

def test_view_is_from_her_side():
    text = games.view(games.replay(OTHELLO, ["D3"]), WHITE)
    assert text.startswith("黑白棋，我执白（○），他执黑（●）。")
    assert "上一步：他下在 D3。" in text and "轮到我。能下的地方：C3 E3 C5。" in text
    assert "黑（●）4 个：D3 D4 E4 D5" in text
    assert " 3 · · · ● · · · ·" in text


def test_view_of_gomoku_lists_no_moves_and_says_the_result():
    assert games.view(games.replay(GOMOKU, ["H8"]), BLACK).endswith("上一步：你下在 H8。\n轮到他。")
    won = games.replay(GOMOKU, ["H8", "H9", "I8", "I9", "J8", "J9", "K8", "K9", "L8"])
    assert games.view(won, WHITE).endswith("下完了，他赢了。")
    assert games.outcome(_finished_othello(), WHITE) == "下完了，他赢了（黑 11，白 0）。"


def _finished_othello() -> Position:
    row = {f"{c}8": BLACK for c in "ABCDEF"}
    pos = _othello({"A1": BLACK, "B1": WHITE, "G8": WHITE} | row)
    return games.play(games.play(pos, BLACK, "C1"), BLACK, "H8")
