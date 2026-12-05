from results.models import School
from results.tenant import resolve_user_school
from results.tenant import user_school_only


def get_school(user):
    """Resolve the school for a user (delegates to the single resolver).

    Historical behaviour preserved: ``user.school`` only, and a superuser with
    no personal school falls back to the first school so legacy platform-wide
    dashboards keep showing data instead of empty states.
    """
    return resolve_user_school(
        user,
        include_profile_links=False,
        superuser_none=False,
        superuser_fallback=True,
    )


__all__ = ["get_school", "resolve_user_school", "user_school_only", "School"]
