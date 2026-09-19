# ---------------- SUBJECT HEADERS ----------------
SUBJECT_HEADERS = ["ENG", "KIS", "MAT", "INTSCI", "PRETECH", "CRE", "SST"]

# ---------------- POINTS MAP (legacy fallback) ----------------
# Kept for backwards compatibility. Live grading goes through the
# configurable engine: results.grading.calculate_grade() uses each school's
# active grading system and falls back to these exact CBC values when no
# system is configured.
POINTS_MAP = {
    "BE2": 1, "BE1": 2,
    "AE2": 3, "AE1": 4,
    "ME2": 5, "ME1": 6,
    "EE2": 7, "EE1": 8,
}

# ---------------- PERFORMANCE LEVEL ----------------
def performance_level(score):
    """Delegates to the configurable grading engine.

    Legacy CBC boundaries are preserved exactly by the engine's fallback, so
    existing callers keep identical behaviour for schools without a custom
    grading system.
    """
    from results.grading import calculate_grade

    return calculate_grade(score)["grade_code"]
