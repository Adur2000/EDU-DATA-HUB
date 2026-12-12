"""The FunZone computer opponent.

The system plays with the same rules as a colleague. Morabaraba (African
chess) looks one move ahead with a small weighted search: it makes a mill
when it can, takes a cow, and keeps the other side from lining up three.
Connect Four takes a winning drop, blocks the other side, and otherwise
plays the middle. Nothing here trusts the browser: the server chooses and
applies the move.
"""
import random

from . import games, morabaraba


def _point_value(index):
    """Inner points are worth more than the outer ring."""
    if index in morabaraba.INNER:
        return 3
    if index in morabaraba.MIDDLE:
        return 2
    return 1


def _mills_ready(points, side):
    """Lines where ``side`` has two cows and the last point is still empty."""
    total = 0
    for a, b, c in morabaraba.MILLS:
        line = (points[a], points[b], points[c])
        if line.count(side) == 2 and line.count("") == 1:
            total += 1
    return total


def morabaraba_move(state):
    """(from_name, to_name) for the computer, or None when it cannot play.

    ``from_name`` is empty for a placement and for the cow it takes.
    """
    legal = morabaraba.legal_moves(state)
    if not legal:
        return None
    side = state["turn"]
    if state.get("capture"):
        # Take the cow that stands on the most useful point.
        target = max(legal, key=lambda m: _point_value(m[1]))[1]
        return ("", morabaraba.point_name(target))

    best = None
    best_score = None
    for frm, to in legal:
        frm_name = morabaraba.point_name(frm) if frm is not None else ""
        to_name = morabaraba.point_name(to)
        try:
            after = morabaraba.move(state, frm_name, to_name)
        except morabaraba.IllegalMove:
            continue
        if after.get("over") and after.get("winner") == side:
            return (frm_name, to_name)
        score = _point_value(to) * 0.6 + random.random() * 0.3
        if after.get("capture"):
            score += 60
            score += max((_point_value(i) for i in morabaraba.captures(after)),
                         default=0)
        else:
            score -= 6 * _mills_ready(after["points"], morabaraba.other(side))
            score += 1.5 * _mills_ready(after["points"], side)
        if best_score is None or score > best_score:
            best_score, best = score, (frm_name, to_name)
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
