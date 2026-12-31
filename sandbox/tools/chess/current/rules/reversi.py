"""黑白棋：无处可下时自动让过，双方都无处可下时数子。"""
NAME = "黑白棋"
SIZE = 8
SURFACE = "blue"
PLACEMENT = "cells"
STARS = ()


def start():
    board = [[0] * SIZE for _ in range(SIZE)]
    middle = SIZE // 2
    board[middle - 1][middle - 1] = board[middle][middle] = 2
    board[middle - 1][middle] = board[middle][middle - 1] = 1
    return board


def flipped(board, color, row, column):
    if board[row][column]:
        return []
    taken = []
    for dr in (-1, 0, 1):
        for dc in (-1, 0, 1):
            if dr == dc == 0:
                continue
            line, r, c = [], row + dr, column + dc
            while 0 <= r < SIZE and 0 <= c < SIZE and board[r][c] == 3 - color:
                line.append((r, c))
                r, c = r + dr, c + dc
            if 0 <= r < SIZE and 0 <= c < SIZE and board[r][c] == color:
                taken.extend(line)
    return taken


def legal(board, color):
    return [(r, c) for r in range(SIZE) for c in range(SIZE) if flipped(board, color, r, c)]


def play(board, color, row, column):
    for r, c in flipped(board, color, row, column):
        board[r][c] = color
    board[row][column] = color
    if legal(board, 3 - color):
        return 3 - color, 0, ""
    if legal(board, color):
        return color, 0, "对面没地方下，这边接着下。"
    black = sum(line.count(1) for line in board)
    white = sum(line.count(2) for line in board)
    return 0, (1 if black > white else 2 if white > black else 0), "和棋了。" if black == white else ""
