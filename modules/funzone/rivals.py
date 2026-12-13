"""The named practice rival of a solo FunZone game.

The old label said "Play the computer". A named person is warmer, and a
colleague is less put off by losing to "Rita" than to a machine. The name
follows the player's own gender on the profile:

* a female player meets Rita,
* a male player meets Morio,
* a player who gave no gender meets Morio.

Only the name changes. The moves still come from ``bot.py``.
"""

RIVAL_FEMALE = "Rita"
RIVAL_DEFAULT = "Morio"


def rival_name(user):
    """The practice rival this player meets."""
    gender = (getattr(user, "gender", "") or "").strip().lower()
    if gender == "female":
        return RIVAL_FEMALE
    return RIVAL_DEFAULT
