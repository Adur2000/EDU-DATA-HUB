from results.models import School


def get_school(user):
    """Resolve the active school for a user.

    School staff: their own school. CEO/superusers (no personal school):
    fall back to the first school so platform-wide dashboards still show
    real data instead of empty states.
    """
    school = getattr(user, "school", None)
    if school is None and getattr(user, "is_superuser", False):
        school = School.objects.first()
    return school
