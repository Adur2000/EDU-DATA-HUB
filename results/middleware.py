from .models import AuditLog
from django.utils.timezone import now
from .models import ActiveSession    
from .models import SystemEvent

class AuditMiddleware:

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):

        response = self.get_response(request)

        if request.user.is_authenticated:

            AuditLog.objects.create(
                user=request.user,
                school=getattr(request.user, "school", None),
                action=request.path,
                ip_address=request.META.get("REMOTE_ADDR")
            )

        return response


class AuditMiddleware:

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):

        response = self.get_response(request)

        if request.user.is_authenticated and request.method in ["POST", "PUT", "DELETE"]:

            SystemEvent.objects.create(
                school=getattr(request.user, "school", None),
                user=request.user,
                event_type=request.method,
                model_name="HTTP_ACTION",
                description=request.path,
                ip_address=self.get_client_ip(request),
            )

        return response

    def get_client_ip(self, request):
        x_forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
        if x_forwarded:
            return x_forwarded.split(",")[0]
        return request.META.get("REMOTE_ADDR")
    


class ActiveUserMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):

        if request.user.is_authenticated:

            session_key = request.session.session_key

            ActiveSession.objects.update_or_create(
                user=request.user,
                session_key=session_key,
                defaults={"last_activity": now(), "is_online": True}
            )

        response = self.get_response(request)
        return response