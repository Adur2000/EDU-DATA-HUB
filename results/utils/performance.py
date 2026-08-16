# ---------------- SUBJECT HEADERS ----------------
SUBJECT_HEADERS = ["ENG", "KIS", "MAT", "INTSCI", "PRETECH", "CRE", "SST"]

# ---------------- POINTS MAP ----------------
POINTS_MAP = {
    "BE2": 1, "BE1": 2,
    "AE2": 3, "AE1": 4,
    "ME2": 5, "ME1": 6,
    "EE2": 7, "EE1": 8,
}

# ---------------- PERFORMANCE LEVEL ----------------
def performance_level(score):
    if 90 <= score <= 99:
        return "EE1"
    elif 75 <= score <= 89:
        return "EE2"
    elif 58 <= score <= 74:
        return "ME1"
    elif 41 <= score <= 57:
        return "ME2"
    elif 31 <= score <= 40:
        return "AE1"
    elif 21 <= score <= 30:
        return "AE2"
    elif 11 <= score <= 20:
        return "BE1"
    elif 0 <= score <= 10:
        return "BE2"
    return ""