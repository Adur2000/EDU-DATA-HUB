"""How FunZone points are won.

The rule is the club rule that football leagues and most board-game clubs
use: 3 points for a win, 1 for a draw, 0 for a loss. A draw is worth less
than a win, so a player is always rewarded for trying to win. A loss costs
nothing, so no one is afraid to play.

Only a game against a colleague scores. A practice game against Rita or
Morio is training: it is fun and it teaches the game, but it never moves the
school table. A strong practice rival must not decide the leaderboard.
"""

POINTS_WIN = 3
POINTS_DRAW = 1
POINTS_LOSS = 0


def score_row(user, matches):
    """``games``, ``wins``, ``draws`` and ``points`` for one player."""
    wins = draws = played = 0
    for match in matches:
        if user.pk not in {match.creator_id, match.opponent_id}:
            continue
        if match.status != "finished":
            continue
        played += 1
        if match.winner_id == user.pk:
            wins += 1
        elif match.winner_id is None:
            draws += 1
    return {
        "games": played,
        "wins": wins,
        "draws": draws,
        "points": wins * POINTS_WIN + draws * POINTS_DRAW,
    }


def rules():
    """Rows for the "How points are won" panel, best result first."""
    return [
        {"result": "Win", "points": POINTS_WIN,
         "note": "Beat a colleague at any game."},
        {"result": "Draw", "points": POINTS_DRAW,
         "note": "A level game. Draughts is the game that can be drawn."},
        {"result": "Loss", "points": POINTS_LOSS,
         "note": "A loss costs nothing. Try again when you like."},
    ]
