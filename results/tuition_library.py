"""Tuition Room entry points into the school library.

Product rules (see the Tuition Management spec):

* **Full-school tenant with the tuition add-on** — the school and its
  Tuition Room share ONE library: these wrappers open the *same* views, with
  the *same* gates (``can_access_library`` + platform subscription) as the
  school side, but rendered inside the Tuition Room shell so nobody is
  bounced to the School Admin Dashboard mid-task. Data is the school's own
  library — nothing is duplicated.
* **Standalone tuition tenant** — there is no school system at all, so the
  tenant gets its own library (records scoped to its own tenant, exactly like
  every other tuition screen). Its gate is the tuition entitlement enforced
  at the URL layer by ``tuition_guard``.

After the entry point, normal library navigation (catalog, loans, kiosk…)
keeps the Tuition Room shell through the sticky ``tuition_library`` session
flag consumed by ``results.tuition_context.tuition_library_shell``.
"""
from functools import wraps

from django.contrib.auth.decorators import login_required

from modules.library import views as lib_views


def _undecorated(view):
    """Strip ``require_perm`` / ``login_required`` / ``subscription_required``
    wrappers so the raw body can be re-gated for standalone tenants."""
    inner = view
    while hasattr(inner, "__wrapped__"):
        inner = inner.__wrapped__
    return inner


def tuition_entry(lib_view):
    """Adapt one library view into a Tuition Room entry point."""
    raw = _undecorated(lib_view)

    @login_required
    def view(request, *args, **kwargs):
        # The URL layer already enforced the tuition entitlement; entering
        # also arms the sticky shell flag for the rest of the library visit.
        request.session["tuition_library"] = True

        school = getattr(request.user, "school", None)
        standalone = school is not None and getattr(
            school, "tenant_mode", "full_school") == "tuition_only"
        if standalone:
            # Own product, own tenant: no school permission matrix and no
            # platform subscription exist for this customer.
            return raw(request, *args, **kwargs)
        # Full-school: exactly the school library's own gates — one library,
        # one permission rule, one dataset.
        return lib_view(request, *args, **kwargs)

    view.__name__ = f"tuition_{getattr(lib_view, '__name__', 'library')}"
    return view


tuition_library = tuition_entry(lib_views.dashboard)
tuition_library_kiosk = tuition_entry(lib_views.kiosk)