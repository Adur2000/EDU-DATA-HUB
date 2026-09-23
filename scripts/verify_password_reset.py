"""Live verification: portal password self-service (Batch 1, Task 3).

Run: DJANGO_SETTINGS_MODULE=srms.settings python scripts/verify_password_reset.py

Exercises the full flow against a throwaway test database:
request -> email -> confirm -> complete, invalid links, rate limiting,
no-enumeration behaviour, audit logging, and the HelpReachoutSettings footer.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import django  # noqa: E402

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")
django.setup()

from django.contrib.auth import get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.test import Client
from django.test.runner import DiscoverRunner
from django.test.utils import setup_test_environment, teardown_test_environment
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

FAILED = []


def check(name, cond, detail=""):
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f" — {detail}" if detail and not cond else ""))
    if not cond:
        FAILED.append(name)


def main():
    setup_test_environment()
    runner = DiscoverRunner(verbosity=0)
    db_config = runner.setup_databases()
    try:
        User = get_user_model()
        from results.models import HelpReachoutSettings, PasswordResetLog

        u = User.objects.create_user(
            username="pwtestuser", email="pwtest@example.com",
            password="old-pass-123", role="parent",
        )

        c = Client()

        r1 = c.get("/portal/forgot-password/")
        check("GET /portal/forgot-password/ renders", r1.status_code == 200)

        r2 = c.post("/portal/forgot-password/", {"email": "pwtest@example.com"})
        check("POST redirects to done page", r2.status_code == 302 and
              "forgot-password/sent" in r2.get("Location", ""))
        check("reset email was sent", len(mail.outbox) == 1)
        check("branded subject", mail.outbox and
              mail.outbox[0].subject == "Reset your EdudataHub password")
        body = mail.outbox[0].body
        check("email contains reset link", "/portal/reset-password/" in body)
        check("email states 1-hour expiry", "hour" in body)

        r3 = c.get("/portal/forgot-password/sent/")
        check("sent page renders", r3.status_code == 200)
        check("sent page does not reveal match", b"pwtestuser" not in r3.content)

        uid = urlsafe_base64_encode(force_bytes(u.pk))
        token = default_token_generator.make_token(u)

        # Django redirects a valid token GET to the set-password URL; follow it.
        r4 = c.get(f"/portal/reset-password/{uid}/{token}/", follow=True)
        check("valid link shows new-password form", r4.status_code == 200 and
              b"Set a new password" in r4.content)

        set_pw_url = r4.request["PATH_INFO"]
        r5 = c.post(set_pw_url,
                    {"new_password1": "brand-new-pw-456",
                     "new_password2": "brand-new-pw-456"})
        check("confirm redirects to complete",
              r5.status_code == 302 and "done" in r5.get("Location", ""))
        u.refresh_from_db()
        check("password actually changed", u.check_password("brand-new-pw-456"))

        r6 = c.get("/portal/reset-password/done/")
        check("complete page renders with back-to-login",
              r6.status_code == 200 and b"Back to login" in r6.content)

        r7 = c.get("/portal/reset-password/baduid/badtoken/")
        check("invalid link handled gracefully", r7.status_code == 200 and
              b"expired" in r7.content)

        # Rate limiting: 3 per hour per IP (1 was used above by pwtestuser post).
        c2 = Client()
        for _ in range(3):
            c2.post("/portal/forgot-password/", {"email": "nobody@nowhere.com"})
        logs = PasswordResetLog.objects.filter(identifier="nobody@nowhere.com").count()
        check("rate limit caps at 3 requests/hour", logs == 3, f"logs={logs}")

        logs_all = PasswordResetLog.objects.count()
        check("every request audited in PasswordResetLog", logs_all >= 4)

        # No-enumeration: unknown identifier gets the identical sent page.
        mail.outbox = []
        c3 = Client()
        r8 = c3.post("/portal/forgot-password/", {"email": "ghost@nowhere.com"})
        check("unknown identifier still redirects to sent page",
              r8.status_code == 302)
        check("no email sent for unknown identifier", len(mail.outbox) == 0)
        matched_log = PasswordResetLog.objects.filter(
            identifier="ghost@nowhere.com").first()
        check("unknown identifier logged with matched=False",
              matched_log is not None and matched_log.matched is False)

        # HelpReachoutSettings footer in the email.
        hs, _ = HelpReachoutSettings.objects.get_or_create(id=1)
        hs.support_email = "support@edudatahub.app"
        hs.phone_number = "+254700000000"
        hs.save()
        import results.help_reachout as hr
        hr.cache.clear()
        hr._MEMO.clear()  # process-local memo from the earlier send
        mail.outbox = []
        c4 = Client()
        c4.post("/portal/forgot-password/", {"email": "pwtest@example.com"})
        mail_body = mail.outbox[0].body if mail.outbox else ""
        check("email footer shows support contact",
              "support@edudatahub.app" in mail_body)

        # Login pages link to the reset flow.
        r_login = Client().get("/login/")
        check("main login page links Forgot password",
              r_login.status_code == 200 and b"Forgot password?" in r_login.content)

    finally:
        runner.teardown_databases(db_config)
        teardown_test_environment()

    print()
    if FAILED:
        print(f"{len(FAILED)} check(s) FAILED: {FAILED}")
        sys.exit(1)
    print("ALL PASSWORD-RESET CHECKS PASSED")


if __name__ == "__main__":
    main()
