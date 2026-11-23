import sys

from django.apps import AppConfig

#: Commands that must not start the background puller.
_NO_SCHEDULER_COMMANDS = {
    "test", "migrate", "makemigrations", "collectstatic", "check", "flush",
    "loaddata", "dumpdata", "shell", "dbshell", "createsuperuser",
}


class AdmissionsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "modules.admissions"
    label = "module_admissions"
    verbose_name = "Admissions & Enrolment"

    def ready(self):
        """Pull response sheets on a timer so staff never click "pull"."""
        if any(command in sys.argv for command in _NO_SCHEDULER_COMMANDS):
            return
        from .sync import start_scheduler
        start_scheduler()
