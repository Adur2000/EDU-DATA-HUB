"""
Example module views.

Convention:
- Reuse auth/gating from core: `results.decorators.subscription_required`
  for subscription checks, and check `SchoolFeatureAccess` /
  `ModulePermission` for feature/user-level gating.
"""
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse

from results.decorators import subscription_required


@login_required
@subscription_required
def example_home(request):
    return HttpResponse("Example module is working.")
