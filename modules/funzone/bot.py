"""The FunZone computer opponent.

The system plays with the same rules as a colleague. Chess looks two moves
ahead with a small minimax search: it takes a free piece and sees the
other side's reply before it moves. Connect Four takes a winning drop,
blocks the other side, and otherwise plays the middle. Nothing here trusts
the browser: the server chooses and applies the move.
"""
import random

from . import chess, games

VALUES = {"P": 1, "N": 3, "B": 3, "R": 5, "Q": 9, "K": 0}

#: Plies the chess search looks ahead. Two plies = our move, then the reply.
SEARCH_DEPTH = 2
MATE = 1000


def _material(board, side):
    total = 0
    for piece in board:
        if not piece:
            continue
        value = VALUES.get(piece[1], 0)
        total += value if piece[0] == side else -value
    return total


def _other(side):
    return "b" if side == "w" else "w"


def _in_check(board, side):
    king = chess._king_sq(board, side)
    return king is not None and chess._attacked(board, king, _other(side))


def _search(state, side, depth):
    """Best score ``side`` can reach, looking ``depth`` more plies ahead.

    A plain negamax: material from the moving side's point of view. A mate
    is worth more than any material, a stalemate is worth nothing.
    """
    moves = chess.legal_moves(state, side)
    if not moves:
        if _in_check(state["board"], side):
            return -MATE + (SEARCH_DEPTH - depth)
        return 0
    if depth <= 0:
        return _material(state["board"], side)
    best = -MATE * 2
    for frm, to, promo in moves:
        after = chess._apply(state, frm, to, promo)
        score = -_search(after, _other(side), depth - 1)
        if score > best:
            best = score
    return best


def chess_move(state):
    """One legal move for the side to move, or None when the game is over."""
    side = state.get("turn")
    legal = chess.legal_moves(state)
    if not legal:
        return None
    best = None
    best_score = None
    for frm, to, promo in legal:
        after = chess._apply(state, frm, to, promo)
        score = -_search(after, _other(side), SEARCH_DEPTH - 1)
        # Small jitter so two equal choices do not always repeat.
        score += random.random() * 0.01
        if best_score is None or score > best_score:
            best_score, best = score, (frm, to)
    return best


def _c4_copy(state):
    return {"cells": [list(col) for col in state["cells"]], "turn": state["turn"],
            "over": False, "winner": None, "reason": "", "last": None}


def _c4_test(state, col, colour):
    """Would dropping ``colour`` in ``col`` win? Does not change state."""
    probe = _c4_copy(state)
    if len(probe["cells"][col]) >= games.ROWS:
        return False
    probe["cells"][col].append(colour)
    return games._four(probe["cells"]) == colour


def connect4_move(state, colour):
    """Column index for the computer, or None when the board is full."""
    open_cols = [c for c in range(games.COLS) if len(state["cells"][c]) < games.ROWS]
    if not open_cols:
        return None
    other = "y" if colour == "r" else "r"
    # 1. Win now.
    for col in open_cols:
        if _c4_test(state, col, colour):
            return col
    # 2. Stop the other side winning next drop.
    for col in open_cols:
        if _c4_test(state, col, other):
            return col
    # 3. Take the middle, then the next columns outward.
    for col in (3, 2, 4, 1, 5, 0, 6):
        if col in open_cols:
            return col
    return open_cols[0]
