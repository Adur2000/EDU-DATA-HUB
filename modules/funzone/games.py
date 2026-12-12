"""Rules for Connect Four, Staff Quiz Duel and Daily Word.

All three are server-authoritative: the browser posts a column, an answer
index or a word, and this module alone decides what happened.
"""
import random
from datetime import date

# ── Connect Four ─────────────────────────────────────────────────────────────
COLS, ROWS = 7, 6


class BadMove(ValueError):
    pass


def connect4_new():
    # ``cells`` is column-major: cells[col][row], row 0 at the bottom.
    return {"cells": [[] for _ in range(COLS)], "turn": "r", "over": False,
            "winner": None, "reason": "", "last": None}


def _four(cells):
    """Colour of a winning line, or None."""
    grid = [[None] * ROWS for _ in range(COLS)]
    for c in range(COLS):
        for r, colour in enumerate(cells[c]):
            grid[c][r] = colour
    for c in range(COLS):
        for r in range(ROWS):
            colour = grid[c][r]
            if not colour:
                continue
            for dc, dr in ((1, 0), (0, 1), (1, 1), (1, -1)):
                if all(0 <= c + dc * i < COLS and 0 <= r + dr * i < ROWS
                       and grid[c + dc * i][r + dr * i] == colour
                       for i in range(4)):
                    return colour
    return None


def connect4_drop(state, col, colour):
    if state.get("over"):
        raise BadMove("This match is already finished.")
    if colour != state["turn"]:
        raise BadMove("It is not your turn.")
    if not 0 <= col < COLS:
        raise BadMove("Choose a column from 1 to 7.")
    if len(state["cells"][col]) >= ROWS:
        raise BadMove("That column is full.")
    state["cells"][col].append(colour)
    state["last"] = {"col": col, "row": len(state["cells"][col]) - 1,
                     "colour": colour}
    winner = _four(state["cells"])
    if winner:
        state.update(over=True, winner=winner, reason="four in a row")
    elif all(len(c) >= ROWS for c in state["cells"]):
        state.update(over=True, winner=None, reason="board full")
    else:
        state["turn"] = "y" if colour == "r" else "r"
    return state


# ── Staff Quiz Duel ──────────────────────────────────────────────────────────
QUIZ_BANK = [
    ("Which planet is known as the Red Planet?",
     ["Venus", "Mars", "Jupiter", "Mercury"], 1),
    ("What is the capital city of Kenya?",
     ["Mombasa", "Kisumu", "Nairobi", "Nakuru"], 2),
    ("How many continents are there?",
     ["Five", "Six", "Seven", "Eight"], 2),
    ("Which gas do plants use for photosynthesis?",
     ["Oxygen", "Carbon dioxide", "Nitrogen", "Hydrogen"], 1),
    ("Who wrote 'Things Fall Apart'?",
     ["Ngugi wa Thiong'o", "Chinua Achebe", "Wole Soyinka", "Mariama Ba"], 1),
    ("What is 15% of 200?",
     ["20", "25", "30", "35"], 2),
    ("Which instrument measures temperature?",
     ["Barometer", "Thermometer", "Altimeter", "Hygrometer"], 1),
    ("What is the largest ocean on Earth?",
     ["Atlantic", "Indian", "Arctic", "Pacific"], 3),
    ("Which word is a synonym of 'brief'?",
     ["Lengthy", "Short", "Loud", "Bright"], 1),
    ("How many sides does a hexagon have?",
     ["Five", "Six", "Seven", "Eight"], 1),
    ("Which organ pumps blood around the body?",
     ["Lungs", "Liver", "Heart", "Kidney"], 2),
    ("What is the boiling point of water at sea level?",
     ["90°C", "95°C", "100°C", "110°C"], 2),
    ("Which language has the most native speakers?",
     ["English", "Mandarin Chinese", "Spanish", "Hindi"], 1),
    ("Who painted the Mona Lisa?",
     ["Michelangelo", "Raphael", "Leonardo da Vinci", "Vincent van Gogh"], 2),
    ("What does 'HTTP' stand for?",
     ["HyperText Transfer Protocol", "High Tech Transfer Process",
      "Hyperlink Text Type Protocol", "Host Transfer Text Program"], 0),
    ("Which is the longest river in Africa?",
     ["Congo", "Niger", "Zambezi", "Nile"], 3),
    ("What is 9 × 8?",
     ["64", "72", "81", "68"], 1),
    ("Which shape has all sides equal and four right angles?",
     ["Rectangle", "Rhombus", "Square", "Trapezium"], 2),
    ("Which vitamin does sunlight help the body make?",
     ["Vitamin A", "Vitamin B12", "Vitamin C", "Vitamin D"], 3),
    ("What is the past tense of 'teach'?",
     ["Teached", "Taught", "Tought", "Teaching"], 1),
    ("Which country is the Great Barrier Reef in?",
     ["Brazil", "Australia", "Indonesia", "Mexico"], 1),
    ("How many minutes are in two and a half hours?",
     ["120", "140", "150", "160"], 2),
    ("Which part of a plant absorbs water?",
     ["Leaf", "Stem", "Root", "Flower"], 2),
    ("What is the smallest prime number?",
     ["0", "1", "2", "3"], 2),
    ("Which currency is used in Japan?",
     ["Won", "Yuan", "Yen", "Ringgit"], 2),
    ("Who is the author of 'Romeo and Juliet'?",
     ["Charles Dickens", "William Shakespeare", "Jane Austen", "George Orwell"], 1),
    ("What force pulls objects towards the Earth?",
     ["Magnetism", "Friction", "Gravity", "Tension"], 2),
    ("Which is a mammal?",
     ["Shark", "Dolphin", "Octopus", "Tuna"], 1),
    ("How many degrees are in a right angle?",
     ["45", "60", "90", "180"], 2),
    ("Which computer part stores data permanently?",
     ["RAM", "CPU", "Hard disk", "Monitor"], 2),
]
QUIZ_ROUNDS = 5
QUIZ_OPTIONS = ["A", "B", "C", "D"]
#: The computer player in a solo quiz duel. It has no user account.
QUIZ_BOT_ID = 0
#: How often the computer answers a question correctly, per skill.
QUIZ_BOT_SKILLS = {"easy": 0.4, "normal": 0.65, "hard": 0.9}
QUIZ_BOT_SKILL_LABELS = {"easy": "Easy", "normal": "Normal", "hard": "Hard"}
QUIZ_BOT_DEFAULT_SKILL = "normal"


def quiz_new(creator_id, opponent_id, rounds=QUIZ_ROUNDS):
    picks = random.sample(QUIZ_BANK, rounds)
    return {
        "questions": [{"q": q, "options": opts, "answer": ans} for q, opts, ans in picks],
        "round": 0,
        "answers": {str(creator_id): [], str(opponent_id): []},
        "scores": {str(creator_id): 0, str(opponent_id): 0},
        "over": False,
        "winner": None,
        "reason": "",
    }


def quiz_answer(state, user_id, choice, creator_id, opponent_id):
    if state.get("over"):
        raise BadMove("This match is already finished.")
    key = str(user_id)
    if key not in state["answers"]:
        raise BadMove("You are not in this match.")
    answers = state["answers"][key]
    if len(answers) > state["round"]:
        raise BadMove("You already answered this round.")
    if not 0 <= choice < 4:
        raise BadMove("Choose one of the four answers.")
    answers.append(choice)
    question = state["questions"][state["round"]]
    if choice == question["answer"]:
        state["scores"][key] += 1
    if all(len(state["answers"][str(pid)]) > state["round"]
           for pid in (creator_id, opponent_id)):
        state["round"] += 1
        if state["round"] >= len(state["questions"]):
            state["over"] = True
            a = state["scores"][str(creator_id)]
            b = state["scores"][str(opponent_id)]
            if a == b:
                state["reason"] = "draw"
            else:
                state["winner"] = str(creator_id if a > b else opponent_id)
                state["reason"] = "higher score"
    return state


def quiz_answered(state, user_id):
    try:
        return len(state["answers"][str(user_id)]) > state["round"]
    except (KeyError, IndexError):
        return False


def quiz_bot_skill(state):
    """``(key, label)`` of the computer's skill for this match."""
    key = (state or {}).get("bot_skill")
    if key not in QUIZ_BOT_SKILLS:
        key = QUIZ_BOT_DEFAULT_SKILL
    return key, QUIZ_BOT_SKILL_LABELS[key]


def quiz_bot_answer(state, player_id):
    """Let the computer answer the round the player has just answered.

    It waits for the player, so the two answers always belong to the same
    round. Its answer is right as often as the chosen skill allows.
    """
    if state.get("over") or quiz_answered(state, QUIZ_BOT_ID):
        return state
    if not quiz_answered(state, player_id):
        return state
    question = state["questions"][state["round"]]
    skill = QUIZ_BOT_SKILLS[quiz_bot_skill(state)[0]]
    if random.random() < skill:
        choice = question["answer"]
    else:
        choice = random.choice([i for i in range(4) if i != question["answer"]])
    return quiz_answer(state, QUIZ_BOT_ID, choice, player_id, QUIZ_BOT_ID)


# ── Daily Word ───────────────────────────────────────────────────────────────
WORD_BANK = [
    "abide", "acute", "adopt", "adore", "after", "agile", "amber", "angel",
    "apple", "arena", "argue", "arise", "armor", "aside", "atlas", "avoid",
    "awake", "baker", "basic", "beach", "begin", "bench", "birth", "blade",
    "blank", "blast", "blend", "bloom", "board", "boost", "brain", "brave",
    "bread", "break", "brick", "bride", "brief", "bring", "broad", "brown",
    "brush", "build", "cabin", "cable", "camel", "candy", "carry", "cedar",
    "chalk", "charm", "chess", "chime", "chord", "claim", "class", "clean",
    "clear", "climb", "clock", "cloud", "coach", "coast", "color", "coral",
    "crane", "crate", "cream", "creek", "crisp", "cross", "crowd", "crown",
    "curve", "dance", "delta", "dense", "depth", "diary", "dream", "dress",
    "drift", "drive", "eager", "early", "earth", "eight", "elbow", "elite",
    "empty", "enjoy", "entry", "equal", "error", "event", "every", "exact",
    "faith", "false", "fancy", "fault", "favor", "feast", "field", "final",
    "flame", "flash", "fleet", "flock", "flour", "fluid", "focus", "forest",
    "frame", "fresh", "front", "frost", "fruit", "giant", "given", "globe",
    "grace", "grain", "grant", "graph", "grass", "great", "green", "guard",
    "guest", "guide", "happy", "heart", "heavy", "honey", "horse", "hotel",
    "house", "human", "ideal", "image", "index", "inner", "input", "jelly",
    "joint", "judge", "juice", "knife", "known", "label", "large", "laser",
    "later", "laugh", "layer", "learn", "lemon", "level", "light", "limit",
    "linen", "liver", "lobby", "local", "logic", "lucky", "magic", "major",
    "maple", "march", "match", "medal", "media", "mercy", "metal", "might",
    "minor", "model", "money", "month", "moral", "motor", "mount", "mouse",
    "music", "night", "noble", "noise", "north", "novel", "nurse", "ocean",
    "offer", "often", "olive", "opera", "orbit", "order", "other", "outer",
    "owner", "paint", "panel", "paper", "party", "peace", "pearl", "phase",
    "phone", "photo", "piano", "piece", "pilot", "pitch", "place", "plain",
    "plane", "plant", "plate", "point", "polar", "power", "press", "price",
    "pride", "prime", "print", "prize", "proof", "proud", "queen", "quick",
    "quiet", "radio", "raise", "rally", "range", "rapid", "reach", "ready",
    "realm", "relay", "rider", "right", "rival", "river", "roast", "robot",
    "rocky", "round", "route", "royal", "rural", "scale", "scene", "scope",
    "score", "sense", "serve", "shade", "shake", "shape", "share", "sharp",
    "sheet", "shell", "shift", "shine", "shirt", "shore", "short", "sight",
    "skill", "slate", "sleep", "slice", "slope", "small", "smart", "smile",
    "smoke", "solar", "solid", "sound", "south", "space", "spark", "speak",
    "speed", "spice", "spine", "spite", "split", "sport", "staff", "stage",
    "stair", "stake", "stand", "start", "state", "steam", "steel", "stick",
    "stock", "stone", "store", "storm", "story", "stove", "study", "style",
    "sugar", "swift", "table", "taste", "teach", "tempo", "thank", "theme",
    "thick", "thing", "think", "three", "tiger", "timer", "title", "today",
    "topic", "total", "touch", "tower", "trace", "track", "trade", "trail",
    "train", "treat", "trend", "trial", "tribe", "trick", "trust", "truth",
    "uncle", "under", "union", "unity", "upper", "urban", "usual", "value",
    "verse", "video", "visit", "vital", "voice", "water", "weave", "wheel",
    "where", "while", "white", "whole", "woman", "world", "worry", "worth",
    "would", "write", "young", "youth", "zebra",
]
WORD_TRIES = 6


def word_of_day(day=None):
    day = day or date.today()
    return WORD_BANK[day.toordinal() % len(WORD_BANK)]


def word_new(day=None):
    day = day or date.today()
    return {"day": day.isoformat(), "word": word_of_day(day), "guesses": [],
            "over": False, "winner": None, "reason": "",
            "max": WORD_TRIES}


def word_feedback(word, guess):
    """Per-letter marks: hit / near / miss, with repeated letters counted once."""
    marks = ["miss"] * 5
    pool = list(word)
    for i, ch in enumerate(guess):
        if ch == word[i]:
            marks[i] = "hit"
            pool[i] = None
    for i, ch in enumerate(guess):
        if marks[i] == "hit":
            continue
        if ch in pool:
            marks[i] = "near"
            pool[pool.index(ch)] = None
    return marks


def word_guess(state, guess, user_id):
    if state.get("over"):
        raise BadMove("Today's puzzle is finished.")
    guess = (guess or "").strip().lower()
    if len(guess) != 5 or not guess.isalpha():
        raise BadMove("Enter a five-letter word.")
    if len(state["guesses"]) >= state["max"]:
        raise BadMove("No attempts left.")
    marks = word_feedback(state["word"], guess)
    state["guesses"].append({"word": guess, "marks": marks,
                             "by": str(user_id)})
    if guess == state["word"]:
        state.update(over=True, winner=str(user_id), reason="solved")
    elif len(state["guesses"]) >= state["max"]:
        state.update(over=True, winner=None, reason="out of tries")
    return state
