"""A pretend brand-new office area, used only by the desk-gate test.

The area has its own namespace (``brand_new_office``) and is not named in
``OFFICE_NAMESPACES``, ``OFFICE_PREFIXES`` or ``OFFICE_URL_NAMES``. The gate
must still close it to the store, finance and kitchen logins.
"""
from django.http import HttpResponse
from django.urls import include, path

from srms.urls import urlpatterns as project_urls


def brand_new_page(request):
    return HttpResponse("A new office page that nobody classified.")


brand_new_area = (
    [path("page/", brand_new_page, name="index")],
    "brand_new_office",
)

urlpatterns = [
    path("brand-new-office/", include(brand_new_area)),
] + project_urls
