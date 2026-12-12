"""The FunZone computer opponent.

The system plays with the same rules as a colleague. Morabaraba (African
chess) looks up to four half-moves ahead: it makes a mill when it can,
takes a cow, and keeps the other side from lining up three. The four
levels set how far it looks.
Connect Four looks several moves ahead with a search that ranks every
reply, so it sees a double threat and stops it before it arrives. Nothing
here trusts the browser: the server chooses and applies the move.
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


def _mills_done(points, side):
    """How many complete mills ``side`` has on the board."""
    return len(morabaraba.mill_points(points, side)) // 3


MB_WIN = 100000


def _mb_value(state, side):
    """Judge a Morabaraba position from ``side``'s point of view."""
    foe = morabaraba.other(side)
    points = state["points"]
    mine = points.count(side) + state["in_hand"][side]
    theirs = points.count(foe) + state["in_hand"][foe]
    score = 12 * (mine - theirs)
    score += 6 * _mills_done(points, side) - 9 * _mills_done(points, foe)
    score += 3 * _mills_ready(points, side) - 5 * _mills_ready(points, foe)
    return score


def _mb_search(state, side, depth, alpha, beta):
    """Score the best play for ``side`` over ``depth`` more half-moves."""
    if state.get("over"):
        return MB_WIN if state.get("winner") == side else -MB_WIN
    if depth <= 0:
        return _mb_value(state, side)
    legal = morabaraba.legal_moves(state)
    if not legal:
        return MB_WIN if state["turn"] == side else -MB_WIN
    mine = state["turn"] == side
    best = -2 * MB_WIN if mine else 2 * MB_WIN
    legal.sort(key=lambda m: _point_value(m[1]), reverse=True)
    for frm, to in legal:
        frm_name = morabaraba.point_name(frm) if frm is not None else ""
        after = morabaraba.move(state, frm_name, morabaraba.point_name(to))
        score = _mb_search(after, side, depth - 1, alpha, beta)
        if mine:
            best = max(best, score)
            alpha = max(alpha, best)
        else:
            best = min(best, score)
            beta = min(beta, best)
        if alpha >= beta:
            break
    return best


def _mb_one_move_score(state, after, side, to):
    """The old one-move guess, for the beginner level."""
    score = _point_value(to) * 0.6 + random.random() * 0.3
    if after.get("capture"):
        score += 60
        score += max((_point_value(i) for i in morabaraba.captures(after)),
                     default=0)
    else:
        score -= 6 * _mills_ready(after["points"], morabaraba.other(side))
        score += 1.5 * _mills_ready(after["points"], side)
    return score


def morabaraba_move(state):
    """(from_name, to_name) for the computer, or None when it cannot play.

    ``from_name`` is empty for a placement and for the cow it takes. How far
    ahead it looks comes from the level saved in the game state.
    """
    legal = morabaraba.legal_moves(state)
    if not legal:
        return None
    side = state["turn"]
    if state.get("capture"):
        # Take the cow that stands on the most useful point.
        target = max(legal, key=lambda m: _point_value(m[1]))[1]
        return ("", morabaraba.point_name(target))

    depth = morabaraba.BOT_LEVELS[morabaraba.bot_level(state)[0]]["depth"]
    best = None
    best_score = None
    legal.sort(key=lambda m: _point_value(m[1]), reverse=True)
    for frm, to in legal:
        frm_name = morabaraba.point_name(frm) if frm is not None else ""
        to_name = morabaraba.point_name(to)
        try:
            after = morabaraba.move(state, frm_name, to_name)
        except morabaraba.IllegalMove:
            continue
        if after.get("over") and after.get("winner") == side:
            return (frm_name, to_name)
        if depth:
            score = _mb_search(after, side, depth, -MB_WIN, MB_WIN)
        else:
            score = _mb_one_move_score(state, after, side, to)
        if best_score is None or score > best_score:
            best_score, best = score, (frm_name, to_name)
    return best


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
