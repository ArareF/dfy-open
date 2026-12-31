"""五子棋：无禁手，先连成五子的一方赢。"""
NAME = "五子棋"
SIZE = 15
SURFACE = "wood"
PLACEMENT = "intersections"
STARS = ((3, 3), (3, 11), (7, 7), (11, 3), (11, 11))


def start():
    return [[0] * SIZE for _ in range(SIZE)]


def legal(board, color):
    return [(r, c) for r in range(SIZE) for c in range(SIZE) if not board[r][c]]


def play(board, color, row, column):
    board[row][column] = color
    for dr, dc in ((1, 0), (0, 1), (1, 1), (1, -1)):
        count = 1
        for sign in (-1, 1):
            r, c = row + dr * sign, column + dc * sign
            while 0 <= r < SIZE and 0 <= c < SIZE and board[r][c] == color:
                count += 1
                r, c = r + dr * sign, c + dc * sign
        if count >= 5:
            return 0, color, ""
    return (3 - color, 0, "") if legal(board, color) else (0, 0, "和棋了。")
