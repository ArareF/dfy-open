"""牌桌上的规则：五子棋、黑白棋。纯函数，不碰身体、不记事件。

局面（Position）不可变：下一步得到新的局面，不合规矩抛 Illegal（原因是给人看的话，不带"你 / 他"，谁下的由调用方说）。
一局只记每一步下在哪（按先后），轮到谁由规则推出来（黑白棋会跳过没地方下的一方），replay 从头摆一遍。
坐标：列字母加行数字（H8），A 在最左，第 1 行在最上面；她看的文字和他的网页用同一套。
"""

from dataclasses import dataclass

BLACK, WHITE = "black", "white"
SIDE_NAMES = {BLACK: "黑", WHITE: "白"}
DRAW = "draw"  # Position.winner：和了
GOMOKU, OTHELLO = "gomoku", "othello"
KINDS = {GOMOKU: "五子棋", OTHELLO: "黑白棋"}  # 牌桌上有的几种，按这个顺序列
SIZES = {GOMOKU: 15, OTHELLO: 8}  # 几路
GOMOKU_ROW = 5  # 连成几个算赢（多于这么多也算，没有禁手）
_COLUMNS = "ABCDEFGHIJKLMNO"
_LINES = ((1, 0), (0, 1), (1, 1), (1, -1))  # 五子棋看的四个方向
_AROUND = _LINES + tuple((-dx, -dy) for dx, dy in _LINES)  # 黑白棋翻子看的八个方向
_STONES = {BLACK: "●", WHITE: "○", None: "·"}


class Illegal(ValueError):
    """这一步不合规矩。"""


@dataclass(frozen=True)
class Position:
    kind: str
    cells: tuple[str | None, ...]  # 一行一行排，从左上角起
    turn: str | None = BLACK  # 轮到谁；下完了是 None
    winner: str | None = None  # 下完了：black / white / draw
    last: str = ""  # 上一步下在哪
    last_side: str | None = None  # 上一步是谁下的
    skipped: str | None = None  # 黑白棋：上一步之后这一方没地方下，被跳过了
    line: tuple[str, ...] = ()  # 五子棋：连成的那一串

    @property
    def size(self) -> int:
        return SIZES[self.kind]

    def at(self, x: int, y: int) -> str | None:
        return self.cells[y * self.size + x]

    def stones(self, side: str) -> list[str]:
        """这一方的子都在哪，一行一行数。"""
        n = self.size
        return [name(i % n, i // n) for i, c in enumerate(self.cells) if c == side]


def other(side: str) -> str:
    return WHITE if side == BLACK else BLACK


def name(x: int, y: int) -> str:
    return f"{_COLUMNS[x]}{y + 1}"


def where(kind: str, at: str) -> tuple[int, int]:
    """坐标认成（列、行，从 0 起）；大小写、前后空格不计较。认不出、出了棋盘抛 Illegal。"""
    n = SIZES[kind]
    text = str(at).strip().upper()
    x = _COLUMNS.find(text[:1]) if text else -1
    if not 0 <= x < n or not text[1:].isdecimal() or not 1 <= int(text[1:]) <= n:
        raise Illegal(f"「{at}」不是棋盘上的位置（列 A～{_COLUMNS[n - 1]}，行 1～{n}，比如 {name(n // 2, n // 2)}）")
    return x, int(text[1:]) - 1


def start(kind: str) -> Position:
    n = SIZES[kind]
    cells: list[str | None] = [None] * (n * n)
    if kind == OTHELLO:
        mid = n // 2
        for x, y, side in ((mid - 1, mid - 1, WHITE), (mid, mid, WHITE), (mid, mid - 1, BLACK), (mid - 1, mid, BLACK)):
            cells[y * n + x] = side
    return Position(kind, tuple(cells))


def replay(kind: str, moves) -> Position:
    """从头摆一遍：每一步是轮到的那一方下的。"""
    pos = start(kind)
    for at in moves:
        pos = play(pos, pos.turn, at)
    return pos


def play(pos: Position, side: str | None, at: str) -> Position:
    """side 在 at 下一步，返回下完的局面。下完了、没轮到、出了棋盘、有子了、（黑白棋）翻不了子，都抛 Illegal。"""
    if pos.turn is None:
        raise Illegal("这一局已经下完了")
    if side != pos.turn:
        raise Illegal(f"现在轮到{SIDE_NAMES[pos.turn]}方")
    x, y = where(pos.kind, at)
    at = name(x, y)
    if pos.at(x, y) is not None:
        raise Illegal(f"{at} 已经有子了")
    n = pos.size
    cells = list(pos.cells)
    cells[y * n + x] = side
    if pos.kind == GOMOKU:
        line = _row(cells, n, x, y, side)
        if line:
            return Position(pos.kind, tuple(cells), None, side, at, side, line=tuple(line))
        if None not in cells:
            return Position(pos.kind, tuple(cells), None, DRAW, at, side)
        return Position(pos.kind, tuple(cells), other(side), None, at, side)
    turned = _flips(pos.cells, n, x, y, side)
    if not turned:
        raise Illegal(f"{at} 夹不住对方的子，不能下")
    for i in turned:
        cells[i] = side
    after = Position(pos.kind, tuple(cells), other(side), None, at, side)
    if _moves(after.cells, n, other(side)):
        return after
    if _moves(after.cells, n, side):  # 对方没地方下：跳过，还是这一方
        return Position(pos.kind, after.cells, side, None, at, side, skipped=other(side))
    black, white = count(after)
    winner = DRAW if black == white else BLACK if black > white else WHITE
    return Position(pos.kind, after.cells, None, winner, at, side)


def legal(pos: Position) -> list[str]:
    """轮到的那一方能下的地方；下完了是空的。"""
    if pos.turn is None:
        return []
    n = pos.size
    if pos.kind == GOMOKU:
        return [name(i % n, i // n) for i, c in enumerate(pos.cells) if c is None]
    return [name(i % n, i // n) for i in _moves(pos.cells, n, pos.turn)]


def count(pos: Position) -> tuple[int, int]:
    """（黑子几个，白子几个）。"""
    return pos.cells.count(BLACK), pos.cells.count(WHITE)


def _row(cells: list, n: int, x: int, y: int, side: str) -> list[str]:
    """刚下的这一子连没连成：连成了返回那一串的坐标，没有是空的。"""
    for dx, dy in _LINES:
        run = [(x, y)]
        for sign in (1, -1):
            cx, cy = x + sign * dx, y + sign * dy
            while 0 <= cx < n and 0 <= cy < n and cells[cy * n + cx] == side:
                run.append((cx, cy))
                cx, cy = cx + sign * dx, cy + sign * dy
        if len(run) >= GOMOKU_ROW:
            return [name(a, b) for a, b in sorted(run)]
    return []


def _flips(cells, n: int, x: int, y: int, side: str) -> list[int]:
    """黑白棋：side 下在这个空位能翻过来的子（在 cells 里的下标）。"""
    out: list[int] = []
    for dx, dy in _AROUND:
        seen = []
        cx, cy = x + dx, y + dy
        while 0 <= cx < n and 0 <= cy < n and cells[cy * n + cx] == other(side):
            seen.append(cy * n + cx)
            cx, cy = cx + dx, cy + dy
        if seen and 0 <= cx < n and 0 <= cy < n and cells[cy * n + cx] == side:
            out += seen
    return out


def _moves(cells, n: int, side: str) -> list[int]:
    return [i for i, c in enumerate(cells) if c is None and _flips(cells, n, i % n, i // n, side)]


# ---- 给她看的文字 ----

def board(pos: Position) -> str:
    """棋盘：一张格子图，加上两边的子各在哪（坐标比数格子可靠）。"""
    n = pos.size
    rows = ["   " + " ".join(_COLUMNS[:n])]
    rows += [f"{y + 1:>2} " + " ".join(_STONES[pos.at(x, y)] for x in range(n)) for y in range(n)]
    for side in (BLACK, WHITE):
        stones = pos.stones(side)
        rows.append(f"{SIDE_NAMES[side]}（{_STONES[side]}）{len(stones)} 个：{' '.join(stones) or '还没有'}")
    return "\n".join(rows)


def view(pos: Position, her: str) -> str:
    """她看到的这一局：下的什么、她执哪边、棋盘、上一步、轮到谁或者结果；黑白棋轮到她时列出能下的地方。"""
    who = {her: "你", other(her): "他"}
    out = [f"{KINDS[pos.kind]}，我执{SIDE_NAMES[her]}（{_STONES[her]}），他执{SIDE_NAMES[other(her)]}"
           f"（{_STONES[other(her)]}）。", board(pos)]
    if pos.last:
        out.append(f"上一步：{who[pos.last_side]}下在 {pos.last}。")
    if pos.skipped:
        out.append(f"{who[pos.skipped]}没有能下的地方，跳过。")
    if pos.turn is None:
        out.append(outcome(pos, her))
    elif pos.turn == her:
        can = f"能下的地方：{' '.join(legal(pos))}。" if pos.kind == OTHELLO else ""
        out.append(f"轮到我。{can}")
    else:
        out.append("轮到他。")
    return "\n".join(out)


def outcome(pos: Position, her: str) -> str:
    """下完了的结果，对她说。"""
    score = ""
    if pos.kind == OTHELLO:
        black, white = count(pos)
        score = f"（黑 {black}，白 {white}）"
    if pos.winner == DRAW:
        return f"下完了，和了{score}。"
    return f"下完了，{'我' if pos.winner == her else '他'}赢了{score}。"
