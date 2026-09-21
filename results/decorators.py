from datetime import date

from django.shortcuts import redirect
from functools import wraps

from .models import SchoolSubscription

#: Days after expiry that still allow full access (mirrors
#: modules.billing.middleware.plan_limit.GRACE_DAYS — kept in sync).
GRACE_DAYS = 3


def subscription_required(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):

        if not request.user.is_authenticated:
            return redirect("login")

        # superuser bypass
        if request.user.is_superuser:
            return view_func(request, *args, **kwargs)

        school = getattr(request.user, "school", None)

        if not school:
            return redirect("no_school")

        sub = SchoolSubscription.objects.filter(school=school).first()

        if not sub or not sub.is_valid():
            # Grace window: a recently expired subscription (≤ GRACE_DAYS)
            # keeps full access so the middleware's renewal funnel — not a
            # hard block — decides what the school sees.
            if sub and sub.is_active and sub.end_date:
                days_late = (date.today() - sub.end_date).days
                if 0 <= days_late <= GRACE_DAYS:
                    return view_func(request, *args, **kwargs)
            return redirect("subscription_expired")

        return view_func(request, *args, **kwargs)

    return wrapper