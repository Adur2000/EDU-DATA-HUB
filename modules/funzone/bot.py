"""The FunZone computer opponent.

Draughts looks several jumps ahead: it takes a piece when it can, keeps its
own pieces safe and pushes a piece toward the far row. The four levels set
how far it looks and how often it plays a loose move.
Connect Four looks several moves ahead with a search that ranks every
reply, so it sees a double threat and stops it before it arrives. Nothing
here trusts the browser: the server chooses and applies the move.
"""
import random
import time

from . import draughts, games

DT_WIN = 100000

#: Seconds one whole computer turn may spend on the search.
DT_TIME_LIMIT = 0.6


class _OutOfTime(Exception):
    """The search reached its time limit."""


def _dt_piece_value(piece, index, side):
    if draughts.is_king(piece):
        return 165
    row = index // 8
    advance = (7 - row) if draughts.side_of(piece) == "w" else row
    return 100 + advance * 3


def _dt_value(state, side):
    """Judge a draughts position from ``side``'s point of view."""
    score = 0
    for index, piece in enumerate(state["board"]):
        if not piece:
            continue
        value = _dt_piece_value(piece, index, side)
        score += value if draughts.side_of(piece) == side else -value
    return score


def _dt_sorted(moves):
    """Jumps first: they win material and cut the search short."""
    return sorted(moves, key=lambda m: abs(int(m[1][1]) - int(m[0][1])), reverse=True)


def _dt_search(state, side, depth, alpha, beta, deadline):
    """Score the best play for ``side`` over ``depth`` more moves."""
    if time.monotonic() > deadline:
        raise _OutOfTime
    if state.get("over"):
        if state.get("winner") == side:
            return DT_WIN - depth
        if state.get("winner") is None:
            return 0
        return -DT_WIN + depth
    if depth <= 0:
        return _dt_value(state, side)
    moves = draughts.legal_moves(state)
    if not moves:
        return -DT_WIN + depth
    mine = state["turn"] == side
    best = -2 * DT_WIN if mine else 2 * DT_WIN
    for frm, to in _dt_sorted(moves):
        after = draughts.move(state, frm, to, note=False)
        # A jump that must be followed by another costs no extra depth.
        turn_moves_on = after.get("chain") is None
        score = _dt_search(after, side, depth - 1 if turn_moves_on else depth,
                           alpha, beta, deadline)
        if mine:
            best = max(best, score)
            alpha = max(alpha, best)
        else:
            best = min(best, score)
            beta = min(beta, best)
        if alpha >= beta:
            break
    return best


def _dt_root(state, side, moves, depth, deadline, first=None):
    """Best move and score after ``depth`` moves of reply."""
    ordered = list(moves)
    if first is not None and first in ordered:
        ordered.remove(first)
        ordered.insert(0, first)
    alpha = -2 * DT_WIN
    best, best_score = None, None
    for frm, to in _dt_sorted(ordered):
        after = draughts.move(state, frm, to, note=False)
        if after.get("over") and after.get("winner") == side:
            return (frm, to), DT_WIN
        score = _dt_search(after, side,
                           depth - 1 if after.get("chain") is None else depth,
                           alpha, 2 * DT_WIN, deadline)
        alpha = max(alpha, score)
        if best_score is None or score > best_score:
            best_score, best = score, (frm, to)
    return best, best_score


def draughts_move(state, deadline=None):
    """``(from_name, to_name)`` for the computer, or None when it cannot play.

    ``deadline`` lets one turn share a single time limit between its jumps.
    """
    legal = draughts.legal_moves(state)
    if not legal:
        return None
    side = state["turn"]
    level = draughts.bot_level(state)[0]
    settings = draughts.BOT_LEVELS[level]
    if settings["slip"] and random.random() < settings["slip"]:
        return random.choice(legal)
    if deadline is None:
        deadline = time.monotonic() + DT_TIME_LIMIT
    best, best_score = None, None
    for depth in range(1, settings["depth"] + 1):
        try:
            candidate, score = _dt_root(state, side, legal, depth, deadline,
                                        first=best)
        except _OutOfTime:
            break
        if candidate is not None:
            best, best_score = candidate, score
        if best_score is not None and best_score >= DT_WIN:
            break
    if best is not None:
        return best
    return legal[0]


#: How many moves ahead the Connect Four search looks, early and late.
C4_DEPTH_OPEN, C4_DEPTH_LATE = 4, 6
#: A score no real position can reach, used for a win or a loss.
C4_WIN = 1_000_000
_C4_WINDOWS = None


def _c4_windows():
    """Every four squares in a line, once."""
    global _C4_WINDOWS
    if _C4_WINDOWS is None:
        out = []
        for c in range(games.COLS):
            for r in range(games.ROWS):
                for dc, dr in ((1, 0), (0, 1), (1, 1), (1, -1)):
                    line = tuple((c + dc * i, r + dr * i) for i in range(4))
                    if all(0 <= x < games.COLS and 0 <= y < games.ROWS
                           for x, y in line):
                        out.append(line)
        _C4_WINDOWS = tuple(out)
    return _C4_WINDOWS


def _c4_copy(state):
    return {"cells": [list(col) for col in state["cells"]], "turn": state["turn"],
            "over": False, "winner": None, "reason": "", "last": None}


def _c4_makes_four(cells, col, row, colour):
    """Does the piece just dropped at ``(col, row)`` make a line of four?"""
    for dc, dr in ((1, 0), (0, 1), (1, 1), (1, -1)):
        run = 1
        for step in (1, -1):
            c, r = col + dc * step, row + dr * step
            while (0 <= c < games.COLS and 0 <= r < len(cells[c])
                   and cells[c][r] == colour):
                run += 1
                c += dc * step
                r += dr * step
        if run >= 4:
            return True
    return False


def _c4_test(state, col, colour):
    """Would dropping ``colour`` in ``col`` win? Does not change state."""
    if len(state["cells"][col]) >= games.ROWS:
        return False
    probe = [list(c) for c in state["cells"]]
    row = len(probe[col])
    probe[col].append(colour)
    return _c4_makes_four(probe, col, row, colour)


def _c4_score(cells, colour):
    """Rank a position that has no four yet, from ``colour``'s side."""
    foe = "y" if colour == "r" else "r"
    total = 3 * cells[3].count(colour)
    for line in _c4_windows():
        mine = theirs = 0
        for c, r in line:
            if r < len(cells[c]):
                if cells[c][r] == colour:
                    mine += 1
                else:
                    theirs += 1
        if mine and theirs:
            continue
        if mine:
            total += (0, 2, 14, 90)[mine]
        elif theirs:
            total -= (0, 2, 16, 100)[theirs]
    return total


def _c4_search(cells, turn, colour, depth, alpha, beta):
    """Best score ``colour`` can reach from here, with alpha-beta cuts."""
    if depth == 0:
        return _c4_score(cells, colour)
    cols = [c for c in (3, 2, 4, 1, 5, 0, 6)
            if len(cells[c]) < games.ROWS]
    if not cols:
        return 0
    mine = turn == colour
    best = -2 * C4_WIN if mine else 2 * C4_WIN
    for col in cols:
        row = len(cells[col])
        cells[col].append(turn)
        if _c4_makes_four(cells, col, row, turn):
            score = C4_WIN - depth if mine else depth - C4_WIN
        else:
            score = _c4_search(cells, "y" if turn == "r" else "r", colour,
                               depth - 1, alpha, beta)
        cells[col].pop()
        if mine:
            best = max(best, score)
            alpha = max(alpha, best)
        else:
            best = min(best, score)
            beta = min(beta, best)
        if alpha >= beta:
            break
    return best


def connect4_move(state, colour):
    """Column index for the computer, or None when the board is full.

    It takes a win at once, stops a four at once, and otherwise searches a
    few moves ahead so it can stop a double threat and build its own.
    """
    open_cols = [c for c in range(games.COLS) if len(state["cells"][c]) < games.ROWS]
    if not open_cols:
        return None
    other = "y" if colour == "r" else "r"
    for col in open_cols:
        if _c4_test(state, col, colour):
            return col
    for col in open_cols:
        if _c4_test(state, col, other):
            return col
    empties = games.COLS * games.ROWS - sum(len(c) for c in state["cells"])
    depth = C4_DEPTH_OPEN if empties >= 24 else C4_DEPTH_LATE
    cells = [list(c) for c in state["cells"]]
    best, best_score = open_cols[0], None
    for col in (3, 2, 4, 1, 5, 0, 6):
        if col not in open_cols:
            continue
        row = len(cells[col])
        cells[col].append(colour)
        score = _c4_search(cells, other, colour, depth - 1, -2 * C4_WIN, 2 * C4_WIN)
        cells[col].pop()
        if best_score is None or score > best_score:
            best, best_score = col, score
    return best

