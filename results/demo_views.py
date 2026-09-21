"""
Demo-mode views.

The login page offers a "Demo mode" option; this view seeds (once, lazily)
the demo school + full dataset and logs the visitor straight in.
"""
from django.contrib.auth import login
from django.shortcuts import redirect

from .demo_seed import ensure_demo_data


def demo_login(request):
    """Log the visitor into the pre-filled demo account."""
    user, school = ensure_demo_data()
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    return redirect("school_admin_dashboard")
