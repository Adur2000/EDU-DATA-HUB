"""Server-authoritative chess rules for FunZone.

The board is a 64-item list of two-letter codes (``"wP"``, ``"bK"`` or
``""``). Rank 0 is the top row (Black's back rank). The module owns every
rule: legal moves, castling, en passant, promotion to queen, check, mate and
stalemate. Clients only send ``from`` and ``to`` squares.
"""
from copy import deepcopy

FILES = "abcdefgh"
START_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR"

KNIGHT = ((-2, -1), (-2, 1), (-1, -2), (-1, 2), (1, -2), (1, 2), (2, -1), (2, 1))
KING = ((-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1))
BISHOP = ((-1, -1), (-1, 1), (1, -1), (1, 1))
ROOK = ((-1, 0), (1, 0), (0, -1), (0, 1))


class IllegalMove(ValueError):
    pass


def _from_fen(fen):
    board = [""] * 64
    rows = fen.split()[0].split("/")
    for r, row in enumerate(rows):
        f = 0
        for ch in row:
            if ch.isdigit():
                f += int(ch)
            else:
                side = "w" if ch.isupper() else "b"
                board[r * 8 + f] = side + ch.upper()
                f += 1
    return board


def new_state(seconds=600):
    return {
        "board": _from_fen(START_FEN),
        "turn": "w",
        "castling": "KQkq",
        "ep": None,
        "halfmove": 0,
        "fullmove": 1,
        "last": None,
        "clocks": {"w": seconds, "b": seconds},
        "tick_at": None,
        "draw_offer": None,
    }


def sq_name(index):
    return f"{FILES[index % 8]}{8 - index // 8}"


def sq_index(name):
    name = (name or "").strip().lower()
    if len(name) != 2 or name[0] not in FILES or name[1] not in "12345678":
        raise IllegalMove("That square does not exist.")
    return (8 - int(name[1])) * 8 + FILES.index(name[0])


def side_of(piece):
    return piece[0] if piece else ""


def _inside(r, f):
    return 0 <= r < 8 and 0 <= f < 8


def _king_sq(board, side):
    target = side + "K"
    for i, piece in enumerate(board):
        if piece == target:
            return i
    return None


def _attacked(board, square, by):
    """Is ``square`` attacked by any ``by`` piece?"""
    r, f = divmod(square, 8)
    pawn_row = r + 1 if by == "w" else r - 1  # a white pawn attacks upward
    for df in (-1, 1):
        if _inside(pawn_row, f + df):
            if board[pawn_row * 8 + f + df] == by + "P":
                return True
    for dr, df in KNIGHT:
        if _inside(r + dr, f + df) and board[(r + dr) * 8 + f + df] == by + "N":
            return True
    for dr, df in KING:
        if _inside(r + dr, f + df) and board[(r + dr) * 8 + f + df] == by + "K":
            return True
    for dr, df in BISHOP + ROOK:
        rr, ff = r + dr, f + df
        while _inside(rr, ff):
            piece = board[rr * 8 + ff]
            if piece:
                if piece[0] == by and piece[1] in ("B", "R", "Q"):
                    # Bishops only on diagonals, rooks only on ranks/files.
                    diag = abs(dr) == abs(df)
                    if (piece[1] == "Q"
                            or (piece[1] == "B" and diag)
                            or (piece[1] == "R" and not diag)):
                        return True
                break
            rr, ff = rr + dr, ff + df
    return False


def _pseudo_moves(state, side, skip_castling=False):
    board = state["board"]
    moves = []
    for index, piece in enumerate(board):
        if not piece or piece[0] != side:
            continue
        r, f = divmod(index, 8)
        kind = piece[1]
        if kind == "P":
            step = -1 if side == "w" else 1
            start_row = 6 if side == "w" else 1
            promo_row = 0 if side == "w" else 7
            one = (r + step, f)
            if _inside(*one) and not board[one[0] * 8 + one[1]]:
                target = one[0] * 8 + one[1]
                moves.append((index, target, "Q" if one[0] == promo_row else None))
                two = (r + 2 * step, f)
                if r == start_row and not board[two[0] * 8 + two[1]]:
                    moves.append((index, two[0] * 8 + two[1], None))
            for df in (-1, 1):
                rr, ff = r + step, f + df
                if not _inside(rr, ff):
                    continue
                target = rr * 8 + ff
                victim = board[target]
                if (victim and victim[0] != side) or target == state.get("ep"):
                    moves.append((index, target, "Q" if rr == promo_row else None))
        elif kind == "N":
            for dr, df in KNIGHT:
                rr, ff = r + dr, f + df
                if _inside(rr, ff) and side_of(board[rr * 8 + ff]) != side:
                    moves.append((index, rr * 8 + ff, None))
        elif kind in ("B", "R", "Q"):
            directions = BISHOP if kind == "B" else ROOK if kind == "R" else BISHOP + ROOK
            for dr, df in directions:
                rr, ff = r + dr, f + df
                while _inside(rr, ff):
                    target = rr * 8 + ff
                    victim = board[target]
                    if not victim:
                        moves.append((index, target, None))
                    else:
                        if victim[0] != side:
                            moves.append((index, target, None))
                        break
                    rr, ff = rr + dr, ff + df
        elif kind == "K":
            for dr, df in KING:
                rr, ff = r + dr, f + df
                if _inside(rr, ff) and side_of(board[rr * 8 + ff]) != side:
                    moves.append((index, rr * 8 + ff, None))
    if not skip_castling:
        rights = state.get("castling", "")
        home = 60 if side == "w" else 4
        king = "wK" if side == "w" else "bK"
        rook = "wR" if side == "w" else "bR"
        enemy = "b" if side == "w" else "w"
        if board[home] == king and not _attacked(board, home, enemy):
            if (side == "w" and "K" in rights) or (side == "b" and "k" in rights):
                if (board[home + 1] == "" and board[home + 2] == ""
                        and board[home + 3] == rook
                        and not _attacked(board, home + 1, enemy)
                        and not _attacked(board, home + 2, enemy)):
                    moves.append((home, home + 2, None))
            if (side == "w" and "Q" in rights) or (side == "b" and "q" in rights):
                if (board[home - 1] == "" and board[home - 2] == ""
                        and board[home - 3] == "" and board[home - 4] == rook
                        and not _attacked(board, home - 1, enemy)
                        and not _attacked(board, home - 2, enemy)):
                    moves.append((home, home - 2, None))
    return moves


def _apply(state, frm, to, promo):
    """Return a new state with the move applied. Assumes it is pseudo-legal."""
    new = deepcopy(state)
    board = new["board"]
    piece = board[frm]
    side = piece[0]
    target = board[to]
    enemy = "b" if side == "w" else "w"
    kind = piece[1]

    board[to] = piece
    board[frm] = ""

    # En passant capture removes the pawn behind the target square.
    if kind == "P" and to == state.get("ep"):
        board[to + (8 if side == "w" else -8)] = ""

    # Castling moves the rook with the king.
    if kind == "K" and abs(to - frm) == 2:
        if to > frm:
            board[frm + 1] = board[frm + 3]
            board[frm + 3] = ""
        else:
            board[frm - 1] = board[frm - 4]
            board[frm - 4] = ""

    if promo:
        board[to] = side + promo

    # Castling rights disappear once a king or rook leaves home.
    rights = set(new.get("castling") or "")
    if kind == "K":
        rights -= {"K", "Q"} if side == "w" else {"k", "q"}
    if kind == "R":
        if frm == 63:
            rights.discard("K")
        elif frm == 56:
            rights.discard("Q")
        elif frm == 7:
            rights.discard("k")
        elif frm == 0:
            rights.discard("q")
    for square, flag in ((63, "K"), (56, "Q"), (7, "k"), (0, "q")):
        if to == square:
            rights.discard(flag)
    new["castling"] = "".join(ch for ch in "KQkq" if ch in rights)

    # A double pawn step sets the en passant square.
    if kind == "P" and abs(to - frm) == 16:
        new["ep"] = (to + frm) // 2
    else:
        new["ep"] = None

    new["halfmove"] = 0 if (kind == "P" or target) else new.get("halfmove", 0) + 1
    new["fullmove"] = new.get("fullmove", 1) + (1 if side == "b" else 0)
    new["turn"] = enemy
    new["last"] = {"from": sq_name(frm), "to": sq_name(to), "piece": piece}
    return new


def legal_moves(state, side=None):
    side = side or state["turn"]
    out = []
    for frm, to, promo in _pseudo_moves(state, side):
        after = _apply(state, frm, to, promo)
        king = _king_sq(after["board"], side)
        if king is not None and _attacked(after["board"], king, "b" if side == "w" else "w"):
            continue
        out.append((frm, to, promo))
    return out


def status(state):
    """(over, winner_side, reason) for the side to move."""
    moves = legal_moves(state)
    if moves:
        return False, None, ""
    side = state["turn"]
    king = _king_sq(state["board"], side)
    if king is not None and _attacked(
            state["board"], king, "b" if side == "w" else "w"):
        return True, ("b" if side == "w" else "w"), "checkmate"
    return True, None, "stalemate"


def move(state, frm_name, to_name):
    """Validate and play a move. Returns the new state or raises IllegalMove."""
    if state.get("turn") is None:
        raise IllegalMove("The game has not started.")
    frm, to = sq_index(frm_name), sq_index(to_name)
    legal = legal_moves(state)
    match = next(((f, t, p) for f, t, p in legal if f == frm and t == to), None)
    if match is None:
        raise IllegalMove("That move is not legal here.")
    new = _apply(state, frm, to, match[2])
    over, winner, reason = status(new)
    new["over"] = over
    new["winner"] = winner
    new["reason"] = reason
    return new
