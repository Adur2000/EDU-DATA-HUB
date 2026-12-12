"""Server-authoritative draughts (checkers) rules for FunZone.

The board has 64 squares and play is on the 32 dark squares. Each side starts
with 12 pieces: the dark side on the top three rows and the light side on the
bottom three. A piece moves one square forward on a diagonal; a jump takes an
opponent piece and must be played when one is available. Several jumps may
follow in one turn, and the same piece must make each of them. A piece that
reaches the far row becomes a king and may then move and jump both ways.

The browser only sends two square names, "e3" and "d4". Every rule lives
here.
"""
from copy import deepcopy

FILES = "abcdefgh"
SIDE_NAMES = {"w": "light", "b": "dark"}
OTHER = {"w": "b", "b": "w"}

#: How far ahead the computer looks. A chain of jumps costs no extra depth.
BOT_LEVELS = {
    "beginner": {"depth": 1, "slip": 0.45, "label": "Beginner"},
    "intermediate": {"depth": 3, "slip": 0.2, "label": "Intermediate"},
    "hard": {"depth": 5, "slip": 0.05, "label": "Hard"},
    "advanced": {"depth": 7, "slip": 0.0, "label": "Advanced"},
}
BOT_LEVEL_ORDER = ("beginner", "intermediate", "hard", "advanced")
BOT_DEFAULT_LEVEL = "intermediate"

#: Forty moves by each side with no capture and no crowning is a draw.
QUIET_LIMIT = 80


class IllegalMove(ValueError):
    pass


def other(side):
    return OTHER[side]


def square_name(index):
    return f"{FILES[index % 8]}{8 - index // 8}"


def square_index(name):
    """Board index for "e3"; raises ``IllegalMove`` for anything else."""
    text = (name or "").strip().lower()
    if len(text) != 2 or text[0] not in FILES or text[1] not in "12345678":
        raise IllegalMove("That is not a square on the board.")
    return (8 - int(text[1])) * 8 + FILES.index(text[0])


def is_dark(index):
    row, col = divmod(index, 8)
    return (row + col) % 2 == 1


def side_of(piece):
    return piece.lower() if piece else ""


def is_king(piece):
    return bool(piece) and piece.isupper()


def _copy_state(state):
    """A cheap copy for the search: the board, and nothing deep."""
    new = dict(state)
    new["board"] = list(state["board"])
    new["history"] = state.get("history") or []
    new["clocks"] = dict(state.get("clocks") or {})
    new["last"] = None
    return new


def new_state(seconds=None):
    board = [""] * 64
    for row in range(3):
        for col in range(8):
            index = row * 8 + col
            if is_dark(index):
                board[index] = "b"
    for row in range(5, 8):
        for col in range(8):
            index = row * 8 + col
            if is_dark(index):
                board[index] = "w"
    return {
        "board": board,
        "turn": "w",
        "chain": None,
        "over": False,
        "winner": None,
        "reason": "",
        "history": [],
        "last": None,
        "quiet": 0,
        "clocks": {"w": int(seconds), "b": int(seconds)} if seconds else {},
    }


def _jump_targets(board, index):
    """Squares a piece on ``index`` may jump to, in one step."""
    piece = board[index]
    if not piece:
        return []
    row, col = divmod(index, 8)
    side = side_of(piece)
    forward = -1 if side == "w" else 1
    rows = (forward, -forward) if is_king(piece) else (forward,)
    out = []
    for dr in rows:
        for dc in (-1, 1):
            mid_row, mid_col = row + dr, col + dc
            land_row, land_col = row + 2 * dr, col + 2 * dc
            if not (0 <= land_row < 8 and 0 <= land_col < 8):
                continue
            middle = board[mid_row * 8 + mid_col]
            land = land_row * 8 + land_col
            if middle and side_of(middle) != side and not board[land]:
                out.append(land)
    return out


def _step_targets(board, index):
    """Empty squares a piece on ``index`` may step to."""
    piece = board[index]
    if not piece:
        return []
    row, col = divmod(index, 8)
    side = side_of(piece)
    forward = -1 if side == "w" else 1
    rows = (forward, -forward) if is_king(piece) else (forward,)
    out = []
    for dr in rows:
        for dc in (-1, 1):
            land_row, land_col = row + dr, col + dc
            if not (0 <= land_row < 8 and 0 <= land_col < 8):
                continue
            land = land_row * 8 + land_col
            if not board[land]:
                out.append(land)
    return out


def _pieces(board, side):
    return [i for i, piece in enumerate(board) if side_of(piece) == side]


def legal_moves(state):
    """Every legal move as ``(from_name, to_name)``.

    A jump is the only legal move while one is available, and once a jump has
    been made the same piece must make the next jump.
    """
    if state.get("over"):
        return []
    board = state["board"]
    side = state["turn"]
    chain = state.get("chain")
    if chain is not None:
        return [(square_name(chain), square_name(land))
                for land in _jump_targets(board, chain)]
    jumps = []
    for index in _pieces(board, side):
        for land in _jump_targets(board, index):
            jumps.append((square_name(index), square_name(land)))
    if jumps:
        return jumps
    steps = []
    for index in _pieces(board, side):
        for land in _step_targets(board, index):
            steps.append((square_name(index), square_name(land)))
    return steps


def captures_from(state, name):
    """Squares the piece on ``name`` jumps to, for the board highlight."""
    if state.get("over"):
        return []
    return [square_name(land)
            for land in _jump_targets(state["board"], square_index(name))]


def _note(state, text):
    state["last"] = {"text": text}
    state["history"] = (state.get("history") or []) + [text]


def move(state, frm_name, to_name, note=True):
    """Play one step: a placing is not part of this game. Returns the new state.

    ``note=False`` skips the move log and the deep copy; the computer's search
    uses that.
    """
    if state.get("over"):
        raise IllegalMove("This game is already finished.")
    legal = legal_moves(state)
    key = ((frm_name or "").strip().lower(), (to_name or "").strip().lower())
    if key not in [(a, b) for a, b in legal]:
        raise IllegalMove("That move is not allowed.")
    new = deepcopy(state) if note else _copy_state(state)
    board = new["board"]
    frm, to = square_index(key[0]), square_index(key[1])
    piece = board[frm]
    side = side_of(piece)
    jumped = ""
    if abs(to // 8 - frm // 8) == 2:
        mid = ((frm // 8 + to // 8) // 2) * 8 + ((frm % 8 + to % 8) // 2)
        jumped = board[mid]
        board[mid] = ""
    board[frm] = ""
    board[to] = piece
    new["quiet"] = 0 if jumped else (state.get("quiet") or 0) + 1

    crowned = False
    if not is_king(piece):
        last_row = 0 if side == "w" else 7
        if to // 8 == last_row:
            board[to] = piece.upper()
            crowned = True

    new["chain"] = None
    must_continue = bool(jumped) and not crowned and _jump_targets(board, to)
    if must_continue:
        # The same piece jumps again, and the turn does not pass.
        new["chain"] = to
    else:
        new["turn"] = other(side)
    new["last"] = None
    if note:
        mark = "×" if jumped else "–"
        text = f"{key[0]}{mark}{key[1]}"
        if is_king(board[to]) and not is_king(piece):
            text += " (king)"
        _note(new, text)
    _settle(new, side)
    return new


def _settle(state, mover):
    """Decide a win or a draw after a step, once the turn can pass."""
    if state.get("over") or state.get("chain") is not None:
        return
    board = state["board"]
    side = state["turn"]
    if not any(side_of(piece) == side for piece in board):
        state.update(over=True, winner=mover, reason="all pieces taken")
        return
    if not legal_moves(state):
        state.update(over=True, winner=mover, reason="no move left")
        return
    if (state.get("quiet") or 0) >= QUIET_LIMIT:
        state.update(over=True, winner=None, reason="draw")


def bot_level(state):
    """``(key, label)`` for the level saved in the game state."""
    key = (state or {}).get("bot_level") or BOT_DEFAULT_LEVEL
    if key not in BOT_LEVELS:
        key = BOT_DEFAULT_LEVEL
    return key, BOT_LEVELS[key]["label"]


def board_rows(state, viewer_side="w"):
    """Squares for the template, top row first.

    Each square carries its name, whether it is a dark square, and the piece
    that stands on it. Only dark squares can hold a piece.
    """
    board = state.get("board") or [""] * 64
    chain = state.get("chain")
    out = []
    for index in range(64):
        piece = board[index]
        out.append({
            "index": index,
            "name": square_name(index),
            "dark": is_dark(index),
            "piece": side_of(piece),
            "king": is_king(piece),
            "mine": side_of(piece) == viewer_side,
            "selected": chain is not None and chain == index,
            "can_jump": bool(chain is not None and chain == index),
        })
    return out
