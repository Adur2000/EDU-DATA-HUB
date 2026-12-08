"""Create the first production superuser from Railway variables.

A freshly deployed site has no database rows, so nobody can sign in until a
superuser exists. Creating one from a shell is an interactive step that a
deploy pipeline cannot perform, and asking for the password in chat would put
a live credential in a transcript.

Instead the deploy reads three variables — ``DEPLOY_ADMIN_USERNAME``,
``DEPLOY_ADMIN_EMAIL`` (optional) and ``DEPLOY_ADMIN_PASSWORD`` — and creates
the account once. The password is only applied to a new account or to one
without a usable password, so changing it later in the app is never undone by
a redeploy. With the variables unset the command is a no-op, which keeps it
safe in the release command of an existing deployment.
"""
import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = ("Create the deploy superuser from DEPLOY_ADMIN_USERNAME / "
            "DEPLOY_ADMIN_EMAIL / DEPLOY_ADMIN_PASSWORD when set.")

    def handle(self, *args, **options):
        username = (os.environ.get("DEPLOY_ADMIN_USERNAME") or "").strip()
        password = os.environ.get("DEPLOY_ADMIN_PASSWORD") or ""
        email = (os.environ.get("DEPLOY_ADMIN_EMAIL") or "").strip()

        if not username or not password:
            self.stdout.write(
                "ensure_deploy_admin: DEPLOY_ADMIN_USERNAME/PASSWORD not "
                "set; skipping.")
            return

        if len(password) < 8:
            self.stderr.write(
                "ensure_deploy_admin: DEPLOY_ADMIN_PASSWORD is shorter than "
                "8 characters; skipping.")
            return

        User = get_user_model()
        user = User.objects.filter(username=username).first()
        created = user is None
        if created:
            user = User(username=username, email=email, role="ceo")
            user.set_password(password)
        elif not user.has_usable_password():
            # An unusable password (e.g. an SSO-only row) would leave the
            # account unable to sign in; give it the deploy password.
            user.set_password(password)

        changed = created
        for field in ("is_staff", "is_superuser", "is_active"):
            if not getattr(user, field):
                setattr(user, field, True)
                changed = True
        if email and user.email != email:
            user.email = email
            changed = True
        if changed:
            user.save()

        self.stdout.write(
            f"ensure_deploy_admin: {'created' if created else 'kept'} "
            f"superuser '{username}'.")
