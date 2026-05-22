from django.shortcuts import redirect
from functools import wraps
from .models import SchoolSubscription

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
            return redirect("subscription_expired")

        return view_func(request, *args, **kwargs)

    return wrapper