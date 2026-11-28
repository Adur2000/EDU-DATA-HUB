"""The EduSport sports registry.

One place defines every supported sport, its playing rules and the scoring
model the matchday engine should use. Competitions store the registry version
they were created with, so a rule change never rewrites history.

The registry is configuration, not data: it is versioned in code and exposed to
templates through :func:`catalogue` / :func:`rules_for`. Competition formats,
squad sizes and scoring interfaces all read from here instead of hard-coding
sport names in views.
"""

#: Bump when a sport's rules change in a way that would alter past results.
RULESET_VERSION = "2.0"

#: Scoring engines. Each competition records which one it uses so the
#: matchday screen knows what to ask for (goals vs sets vs points vs times).
SCORING = {
    "goals": "Goals",
    "sets": "Sets and points",
    "points": "Points",
    "runs": "Runs and wickets",
    "tries": "Tries and conversions",
    "timed": "Times and distances",
    "frames": "Frames and boards",
}

SPORTS = {
    "football": {
        "name": "Football", "icon": "⚽", "scoring": "goals",
        "squad": 18, "starters": 11, "periods": 2, "period_minutes": 45,
        "draws": True, "positions": (
            "Goalkeeper", "Right back", "Centre back", "Left back",
            "Defensive midfield", "Central midfield", "Attacking midfield",
            "Right wing", "Left wing", "Striker",
        ),
        "officials": ("Referee", "Assistant referee", "Fourth official"),
    },
    "volleyball": {
        "name": "Volleyball", "icon": "🏐", "scoring": "sets",
        "squad": 14, "starters": 6, "periods": 5, "period_minutes": 0,
        "draws": False, "positions": (
            "Setter", "Outside hitter", "Opposite", "Middle blocker",
            "Libero", "Defensive specialist",
        ),
        "officials": ("First referee", "Second referee", "Scorer"),
    },
    "handball": {
        "name": "Handball", "icon": "🤾", "scoring": "goals",
        "squad": 16, "starters": 7, "periods": 2, "period_minutes": 30,
        "draws": True, "positions": (
            "Goalkeeper", "Left wing", "Left back", "Centre back",
            "Right back", "Right wing", "Pivot",
        ),
        "officials": ("Referee", "Delegate", "Timekeeper"),
    },
    "netball": {
        "name": "Netball", "icon": "🏐", "scoring": "goals",
        "squad": 12, "starters": 7, "periods": 4, "period_minutes": 15,
        "draws": True, "positions": (
            "Goal shooter", "Goal attack", "Wing attack", "Centre",
            "Wing defence", "Goal defence", "Goal keeper",
        ),
        "officials": ("Umpire", "Scorer", "Timekeeper"),
    },
    "basketball": {
        "name": "Basketball", "icon": "🏀", "scoring": "points",
        "squad": 12, "starters": 5, "periods": 4, "period_minutes": 10,
        "draws": False, "positions": (
            "Point guard", "Shooting guard", "Small forward",
            "Power forward", "Centre",
        ),
        "officials": ("Crew chief", "Umpire", "Scorer"),
    },
    "rugby": {
        "name": "Rugby", "icon": "🏉", "scoring": "tries",
        "squad": 23, "starters": 15, "periods": 2, "period_minutes": 40,
        "draws": True, "positions": (
            "Prop", "Hooker", "Lock", "Flanker", "Number eight", "Scrum half",
            "Fly half", "Wing", "Centre", "Full back",
        ),
        "officials": ("Referee", "Touch judge", "Television match official"),
    },
    "athletics": {
        "name": "Athletics", "icon": "🏃", "scoring": "timed",
        "squad": 0, "starters": 0, "periods": 1, "period_minutes": 0,
        "draws": False, "positions": ("Sprinter", "Middle distance", "Distance",
                                      "Hurdler", "Relay", "Jumps", "Throws"),
        "officials": ("Starter", "Track judge", "Field judge"),
    },
    "swimming": {
        "name": "Swimming", "icon": "🏊", "scoring": "timed",
        "squad": 0, "starters": 0, "periods": 1, "period_minutes": 0,
        "draws": False, "positions": ("Freestyle", "Backstroke", "Breaststroke",
                                      "Butterfly", "Individual medley", "Relay"),
        "officials": ("Referee", "Starter", "Timekeeper"),
    },
    "hockey": {
        "name": "Hockey", "icon": "🏑", "scoring": "goals",
        "squad": 18, "starters": 11, "periods": 4, "period_minutes": 15,
        "draws": True, "positions": (
            "Goalkeeper", "Full back", "Half back", "Midfielder",
            "Inside forward", "Winger", "Centre forward",
        ),
        "officials": ("Umpire", "Technical officer", "Judge"),
    },
    "cricket": {
        "name": "Cricket", "icon": "🏏", "scoring": "runs",
        "squad": 15, "starters": 11, "periods": 2, "period_minutes": 0,
        "draws": True, "positions": ("Batter", "Bowler", "All-rounder",
                                     "Wicket keeper"),
        "officials": ("Umpire", "Scorer", "Match referee"),
    },
    "tennis": {
        "name": "Tennis", "icon": "🎾", "scoring": "sets",
        "squad": 4, "starters": 2, "periods": 3, "period_minutes": 0,
        "draws": False, "positions": ("Singles", "Doubles", "Mixed doubles"),
        "officials": ("Chair umpire", "Line judge"),
    },
    "badminton": {
        "name": "Badminton", "icon": "🏸", "scoring": "sets",
        "squad": 6, "starters": 2, "periods": 3, "period_minutes": 0,
        "draws": False, "positions": ("Singles", "Doubles", "Mixed doubles"),
        "officials": ("Umpire", "Service judge"),
    },
    "table_tennis": {
        "name": "Table tennis", "icon": "🏓", "scoring": "sets",
        "squad": 6, "starters": 1, "periods": 7, "period_minutes": 0,
        "draws": False, "positions": ("Singles", "Doubles", "Team"),
        "officials": ("Umpire", "Assistant umpire"),
    },
    "chess": {
        "name": "Chess", "icon": "♟️", "scoring": "frames",
        "squad": 6, "starters": 1, "periods": 1, "period_minutes": 0,
        "draws": True, "positions": ("Board 1", "Board 2", "Board 3", "Board 4"),
        "officials": ("Arbiter",),
    },
    "baseball": {
        "name": "Baseball", "icon": "⚾", "scoring": "runs",
        "squad": 20, "starters": 9, "periods": 9, "period_minutes": 0,
        "draws": False, "positions": ("Pitcher", "Catcher", "First base",
                                      "Second base", "Third base", "Shortstop",
                                      "Left field", "Centre field", "Right field"),
        "officials": ("Plate umpire", "Field umpire", "Scorer"),
    },
    "softball": {
        "name": "Softball", "icon": "🥎", "scoring": "runs",
        "squad": 18, "starters": 9, "periods": 7, "period_minutes": 0,
        "draws": False, "positions": ("Pitcher", "Catcher", "First base",
                                      "Second base", "Third base", "Shortstop",
                                      "Left field", "Centre field", "Right field"),
        "officials": ("Plate umpire", "Field umpire", "Scorer"),
    },
    "cycling": {
        "name": "Cycling", "icon": "🚴", "scoring": "timed",
        "squad": 0, "starters": 0, "periods": 1, "period_minutes": 0,
        "draws": False, "positions": ("Road", "Track", "Mountain bike", "BMX"),
        "officials": ("Commissaire", "Timekeeper"),
    },
    "gymnastics": {
        "name": "Gymnastics", "icon": "🤸", "scoring": "points",
        "squad": 0, "starters": 0, "periods": 1, "period_minutes": 0,
        "draws": False, "positions": ("Floor", "Vault", "Bars", "Beam", "Rings"),
        "officials": ("Judge", "Technical controller"),
    },
    "martial_arts": {
        "name": "Martial arts", "icon": "🥋", "scoring": "points",
        "squad": 0, "starters": 2, "periods": 3, "period_minutes": 3,
        "draws": False, "positions": ("Athlete", "Coach"),
        "officials": ("Referee", "Judge"),
    },
    "boxing": {
        "name": "Boxing", "icon": "🥊", "scoring": "points",
        "squad": 0, "starters": 2, "periods": 3, "period_minutes": 3,
        "draws": False, "positions": ("Light flyweight", "Flyweight", "Bantamweight",
                                      "Lightweight", "Welterweight", "Middleweight",
                                      "Heavyweight"),
        "officials": ("Referee", "Judge"),
    },
    "wrestling": {
        "name": "Wrestling", "icon": "🤼", "scoring": "points",
        "squad": 0, "starters": 2, "periods": 2, "period_minutes": 3,
        "draws": False, "positions": ("Freestyle", "Greco-Roman"),
        "officials": ("Mat referee", "Judge"),
    },
    "other": {
        "name": "Other sport", "icon": "🏅", "scoring": "points",
        "squad": 0, "starters": 0, "periods": 1, "period_minutes": 0,
        "draws": True, "positions": ("Player",),
        "officials": ("Official",),
    },
}

#: Competition formats the engine can generate, with the labels the UI shows.
FORMATS = (
    ("league", "Single round robin"),
    ("league_double", "Double round robin"),
    ("knockout", "Single elimination"),
    ("groups_knockout", "Groups then knockout"),
    ("groups", "Groups only"),
)

#: Formats that need a group stage.
GROUP_FORMATS = frozenset({"groups", "groups_knockout"})
ROUND_ROBIN_FORMATS = frozenset({"league", "league_double"})


def catalogue():
    """Every sport as a list the UI can iterate (code, name, icon, scoring)."""
    return [
        {"code": code, "name": sport["name"], "icon": sport["icon"],
         "scoring": sport["scoring"], "squad": sport["squad"],
         "starters": sport["starters"]}
        for code, sport in SPORTS.items()
    ]


def rules_for(sport_code):
    """Rules for a sport, falling back to the configurable open sport."""
    return SPORTS.get(sport_code, SPORTS["other"])


def sport_name(sport_code):
    return rules_for(sport_code)["name"]


def positions_for(sport_code):
    return rules_for(sport_code)["positions"]


def scoring_label(sport_code):
    return SCORING.get(rules_for(sport_code)["scoring"], "Points")
