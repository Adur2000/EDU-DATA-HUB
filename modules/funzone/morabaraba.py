"""Server-authoritative Morabaraba rules for FunZone.

Morabaraba is the Southern African board game often called "African chess".
The board has 24 points on three rings joined by four spokes. Each player
has 12 cows. Both place their cows first, then move them along the lines.
Three cows in a row on a line is a mill and takes one opponent cow. A
player down to three cows may fly to any empty point. A player who drops
below three cows, or cannot move, loses.

The browser only sends point names. Every rule lives here, exactly like
the chess module it replaces.
"""
from copy import deepcopy

FILES = "abcdefg"
COWS = 12
#: A player with fewer cows than this has lost.
FEWEST = 3

#: (row, col) on a 7x7 grid: three rings, clockwise from the top-left.
OUTER = tuple(range(0, 8))
MIDDLE = tuple(range(8, 16))
INNER = tuple(range(16, 24))
RINGS = (OUTER, MIDDLE, INNER)
POINTS = (
    (0, 0), (0, 3), (0, 6), (3, 6), (6, 6), (6, 3), (6, 0), (3, 0),
    (1, 1), (1, 3), (1, 5), (3, 5), (5, 5), (5, 3), (5, 1), (3, 1),
    (2, 2), (2, 3), (2, 4), (3, 4), (4, 4), (4, 3), (4, 2), (3, 2),
)

#: Every line of three points. A mill is three own cows on one of them.
MILLS = tuple(
    (ring[i], ring[(i + 1) % 8], ring[(i + 2) % 8])
    for ring in RINGS for i in (0, 2, 4, 6)
) + (
    (1, 9, 17), (3, 11, 19), (5, 13, 21), (7, 15, 23),
)

#: The four spokes join the rings.
SPOKES = ((1, 9), (9, 17), (3, 11), (11, 19),
          (5, 13), (13, 21), (7, 15), (15, 23))


#: How far ahead the computer looks, by level. "depth" is the number of
#: replies it searches after its own move, so 0 is a one-move guess.
BOT_LEVELS = {
    "beginner": {"depth": 0, "slip": 0.45, "label": "Beginner"},
    "intermediate": {"depth": 1, "slip": 0.2, "label": "Intermediate"},
    "hard": {"depth": 2, "slip": 0.05, "label": "Hard"},
    "advanced": {"depth": 3, "slip": 0.0, "label": "Advanced"},
}
BOT_LEVEL_ORDER = ("beginner", "intermediate", "hard", "advanced")
BOT_DEFAULT_LEVEL = "intermediate"


class IllegalMove(ValueError):
    pass


def bot_level(state):
    """``(key, label)`` of the computer's level for this game."""
    key = (state or {}).get("bot_level")
    if key not in BOT_LEVELS:
        key = BOT_DEFAULT_LEVEL
    return key, BOT_LEVELS[key]["label"]


def _build_adjacent():
    links = {i: set() for i in range(24)}
    for ring in RINGS:
        for i in range(8):
            a, b = ring[i], ring[(i + 1) % 8]
            links[a].add(b)
            links[b].add(a)
    for a, b in SPOKES:
        links[a].add(b)
        links[b].add(a)
    return {k: tuple(sorted(v)) for k, v in links.items()}


ADJACENT = _build_adjacent()

#: name <-> index, e.g. point 0 is "a7" (top-left of the outer ring).
NAMES = {}
INDEX = {}
for _i, (_r, _c) in enumerate(POINTS):
    _name = f"{FILES[_c]}{7 - _r}"
    NAMES[_i] = _name
    INDEX[_name] = _i


def point_name(index):
    return NAMES[index]


def point_index(name):
    name = (name or "").strip().lower()
    if name not in INDEX:
        raise IllegalMove("That point does not exist.")
    return INDEX[name]


def side_of(piece):
    return piece or ""


def other(side):
    return "b" if side == "w" else "w"


def new_state(seconds=600):
    return {
        "points": [""] * 24,
        "turn": "w",
        "in_hand": {"w": COWS, "b": COWS},
        "phase": "place",
        "capture": False,
        "over": False,
        "winner": None,
        "reason": "",
        "last": None,
        "history": [],
        "clocks": {"w": seconds, "b": seconds},
        "tick_at": None,
        "draw_offer": None,
    }


def _on_board(state, side):
    return state["points"].count(side)


#: Only the lines that cross one point, so a mill check reads four lines.
LINES_THROUGH = {i: tuple(line for line in MILLS if i in line)
                 for i in range(24)}


def _in_mill(points, index, side):
    return any(points[a] == points[b] == points[c] == side
               for a, b, c in LINES_THROUGH[index])


def mill_points(points, side):
    """Every point of ``side`` that sits in a complete mill."""
    out = set()
    for a, b, c in MILLS:
        if points[a] == points[b] == points[c] == side:
            out.update((a, b, c))
    return out


def _can_take(state, target, taker):
    """May ``taker`` remove the cow on ``target``?"""
    points = state["points"]
    if points[target] != other(taker):
        return False
    victim = other(taker)
    safe = mill_points(points, victim)
    if target in safe and len(safe) < _on_board(state, victim):
        return False  # a cow in a mill is safe while others stand outside
    return True


def captures(state):
    """Points the side to move may remove right now.

    The safe cows are found once for the whole board instead of once for
    every point; the computer calls this at every step of its search.
    """
    points = state["points"]
    victim = other(state["turn"])
    safe = mill_points(points, victim)
    outside = points.count(victim) - len(safe)
    return [i for i in range(24)
            if points[i] == victim and not (i in safe and outside > 0)]


def _can_fly(state, side):
    return _on_board(state, side) == FEWEST


def _targets(state, frm):
    """Empty points the cow on ``frm`` may move to."""
    side = state["turn"]
    points = state["points"]
    if points[frm] != side:
        return []
    steps = range(24) if _can_fly(state, side) else ADJACENT[frm]
    return [i for i in steps if not points[i]]


def legal_moves(state):
    """Legal moves as ``(frm, to)``; ``frm`` is None for a placement.

    A pending capture is returned as ``(None, target)``.
    """
    points = state["points"]
    side = state["turn"]
    if state.get("over"):
        return []
    if state.get("capture"):
        return [(None, i) for i in captures(state)]
    if state["phase"] == "place":
        return [(None, i) for i in range(24) if not points[i]]
    out = []
    for i in range(24):
        if points[i] == side:
            out.extend((i, t) for t in _targets(state, i))
    return out


def _after_turn(state):
    """Set the turn, or the win, once a place or move is done."""
    side = state["turn"]
    foe = other(side)
    points = state["points"]
    if state["in_hand"][side] == 0 and state["in_hand"][foe] == 0:
        state["phase"] = "move"
    if _on_board(state, foe) + state["in_hand"][foe] < FEWEST:
        state["over"] = True
        state["winner"] = side
        state["reason"] = "fewer than three cows"
        return
    state["turn"] = foe
    if state["phase"] == "move" and not _has_move(state, foe):
        state["over"] = True
        state["winner"] = side
        state["reason"] = "no move left"


def _has_move(state, side):
    points = state["points"]
    if state["in_hand"][side]:
        return any(not p for p in points)
    if _on_board(state, side) == FEWEST:
        return any(not p for p in points)
    for i, piece in enumerate(points):
        if piece == side and any(not points[j] for j in ADJACENT[i]):
            return True
    return False


def _note(state, text):
    state["last"] = {"text": text}
    state["history"] = (state.get("history") or []) + [text]


def _copy_state(state):
    """A cheap copy for the computer's search: no history, no deep copy."""
    new = dict(state)
    new["points"] = list(state["points"])
    new["in_hand"] = dict(state["in_hand"])
    new["clocks"] = dict(state.get("clocks") or {})
    new["history"] = state.get("history") or []
    new["last"] = None
    return new


def move(state, frm_name, to_name, note=True):
    """Play one placing, move or capture. Returns the new state.

    ``from`` is empty for a placement or a capture. ``note=False`` skips the
    move log and uses a light copy; the computer's search uses that.
    """
    if state.get("over"):
        raise IllegalMove("This game is already finished.")
    new = deepcopy(state) if note else _copy_state(state)
    points = new["points"]
    side = new["turn"]
    to = point_index(to_name)

    if new.get("capture"):
        if not _can_take(new, to, side):
            raise IllegalMove("You cannot take that cow.")
        points[to] = ""
        new["capture"] = False
        if note:
            _note(new, f"takes {point_name(to)}")
        _after_turn(new)
        _settle(new)
        return new

    if points[to]:
        raise IllegalMove("That point is not empty.")
    if new["phase"] == "place":
        if not new["in_hand"][side]:
            raise IllegalMove("All your cows are placed.")
        points[to] = side
        new["in_hand"][side] -= 1
        if note:
            _note(new, f"places {point_name(to)}")
    else:
        if not frm_name:
            raise IllegalMove("Choose the cow you want to move.")
        frm = point_index(frm_name)
        if points[frm] != side:
            raise IllegalMove("That is not your cow.")
        if to not in _targets(new, frm):
            raise IllegalMove("That cow cannot move there.")
        points[frm] = ""
        points[to] = side
        if note:
            _note(new, f"moves {point_name(frm)}–{point_name(to)}")

    if _in_mill(points, to, side) and captures(new):
        new["capture"] = True
        if note:
            new["last"]["mill"] = True
        _settle(new)
        return new
    _after_turn(new)
    _settle(new)
    return new


def _settle(state):
    """A mill with nothing to take must not stall the game."""
    if state.get("over") or not state.get("capture"):
        return
    if not captures(state):
        state["capture"] = False
        _after_turn(state)


def status(state):
    """(over, winner_side, reason) for the side to move."""
    if state.get("over"):
        return True, state.get("winner"), state.get("reason") or "finished"
    return False, None, ""
