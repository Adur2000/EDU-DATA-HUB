"""The ``/healthz`` endpoint used by Railway, Cloudflare and the preview watchdog.

It always answers 200. That is deliberate: the preview supervisor restarts the
worker after three non-200 probes, so a misconfigured mailer — or a cache
backend that is briefly unreachable — must never bounce a server that is
serving pages correctly. Liveness stays "can this process answer", and the
body carries the readiness detail for a monitor to alert on.
"""
from django.http import JsonResponse

from .readiness import readiness_report


def healthz(request):
    return JsonResponse(readiness_report())
