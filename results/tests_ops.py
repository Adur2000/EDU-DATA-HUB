"""Operational tests: readiness signals, deploy checks, login throttling and
off-site backups.

These cover the things that fail silently in production — a mailer that only
prints to the log, an empty ADMINS list, an unlocked portal login, a backup
that never leaves the container.
"""
import sqlite3
import sys
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import mock

from django.core import checks, mail
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError, OutputWrapper
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from results import backups, login_throttle, pg_backup
from results.management.commands import backup_database
from results.readiness import email_status, readiness_report

CONSOLE = "django.core.mail.backends.console.EmailBackend"
RESEND = "anymail.backends.resend.EmailBackend"


class ReadinessTests(TestCase):
    @override_settings(EMAIL_BACKEND=CONSOLE)
    def test_console_mailer_is_reported_as_not_delivering(self):
        status = email_status()
        self.assertFalse(status["delivers_mail"])
        self.assertFalse(status["ok"])
        self.assertIn("log", status["detail"])

    @override_settings(EMAIL_BACKEND=RESEND)
    def test_real_mailer_is_reported_as_delivering(self):
        status = email_status()
        self.assertTrue(status["delivers_mail"])
        self.assertTrue(status["ok"])
        self.assertEqual(status["detail"], "")

    @override_settings(EMAIL_BACKEND=CONSOLE)
    def test_readiness_report_flags_the_mailer_without_failing_health(self):
        report = readiness_report()
        self.assertEqual(report["status"], "degraded")
        self.assertIn("email", report["degraded"])
        self.assertTrue(report["checks"]["database"]["ok"])

    @override_settings(EMAIL_BACKEND=CONSOLE)
    def test_healthz_answers_200_even_when_degraded(self):
        response = self.client.get("/healthz")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["status"], "degraded")
        self.assertEqual(payload["checks"]["email"]["backend"],
                         "EmailBackend")


class DeployCheckTests(SimpleTestCase):
    def _ids(self):
        # Deploy checks only run with include_deployment_checks=True, which is
        # exactly what ``manage.py check --deploy`` sets.
        return {message.id for message in
                checks.run_checks(include_deployment_checks=True)}

    @override_settings(EMAIL_BACKEND=CONSOLE, ADMINS=[("Team", "team@example.com")])
    def test_console_mailer_is_a_deploy_warning(self):
        self.assertIn("results.W010", self._ids())

    @override_settings(EMAIL_BACKEND=RESEND, ADMINS=[("Team", "team@example.com")])
    def test_real_mailer_is_not_a_deploy_warning(self):
        self.assertNotIn("results.W010", self._ids())

    @override_settings(EMAIL_BACKEND=RESEND, ADMINS=[])
    def test_empty_admins_is_a_deploy_warning(self):
        self.assertIn("results.W011", self._ids())

    @override_settings(EMAIL_BACKEND=RESEND, ADMINS=[("Team", "team@example.com")])
    def test_configured_deployment_has_no_notification_warnings(self):
        ids = self._ids()
        self.assertNotIn("results.W010", ids)
        self.assertNotIn("results.W011", ids)


class SendTestEmailCommandTests(SimpleTestCase):
    """`send_test_email` must prove delivery, or say plainly why it cannot."""

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        DEFAULT_FROM_EMAIL="EduData Hub <no-reply@example.com>",
    )
    def test_it_sends_one_message_and_reports_success(self):
        mail.outbox.clear()
        out = StringIO()
        call_command("send_test_email", "owner@example.com", stdout=out)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["owner@example.com"])
        self.assertIn("no-reply@example.com", mail.outbox[0].from_email)
        self.assertIn("Accepted", out.getvalue())

    @override_settings(EMAIL_BACKEND=CONSOLE)
    def test_it_warns_that_the_console_backend_sends_nothing(self):
        out = StringIO()
        call_command("send_test_email", "owner@example.com", stdout=out)
        self.assertIn("Set RESEND_API_KEY", out.getvalue())

    @override_settings(EMAIL_BACKEND=CONSOLE)
    def test_a_bad_address_is_refused(self):
        with self.assertRaises(CommandError):
            call_command("send_test_email", "not-an-address",
                         stdout=StringIO())


class PortalLoginThrottleTests(TestCase):
    """Portal identifiers are short and guessable — the form needs a lockout."""

    def setUp(self):
        cache.clear()

    def tearDown(self):
        cache.clear()

    def _post(self):
        return self.client.post(
            reverse("portal_login"),
            {"username": "ABC:STU-0001", "password": "wrong"},
        )

    def test_lockout_after_repeated_failures(self):
        for _ in range(login_throttle.MAX_FAILURES_PER_IDENTITY):
            self.assertEqual(self._post().status_code, 200)
        response = self._post()
        self.assertEqual(response.status_code, 429)
        self.assertContains(response, "Too many failed sign-in attempts",
                            status_code=429)

    def test_other_identifiers_are_not_locked_by_one_attack(self):
        for _ in range(login_throttle.MAX_FAILURES_PER_IDENTITY):
            self._post()
        response = self.client.post(
            reverse("portal_login"),
            {"username": "ABC:STU-9999", "password": "wrong"},
        )
        self.assertEqual(response.status_code, 200)


class BackupUploadTests(SimpleTestCase):
    def test_upload_is_off_without_a_bucket(self):
        with override_settings(BACKUP_S3_BUCKET=""):
            self.assertFalse(backups.upload_enabled())

    def test_upload_uses_bucket_and_prefix(self):
        calls = {}

        class FakeClient:
            def __init__(self, **kwargs):
                calls["client_kwargs"] = kwargs

            def upload_file(self, filename, bucket, key):
                calls.update(filename=filename, bucket=bucket, key=key)

        fake_boto3 = SimpleNamespace(client=lambda *a, **k: FakeClient(**k))
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "db-2026-12-05-0200.sqlite3"
            path.write_bytes(b"sqlite-bytes")
            with override_settings(
                BACKUP_S3_BUCKET="edudata-backups",
                BACKUP_S3_PREFIX="nightly",
                BACKUP_S3_ENDPOINT_URL="https://example.r2.cloudflarestorage.com",
                BACKUP_S3_REGION="auto",
            ), mock.patch.dict(sys.modules, {"boto3": fake_boto3}):
                key = backups.upload_backup(path)

        self.assertEqual(key, "nightly/db-2026-12-05-0200.sqlite3")
        self.assertEqual(calls["bucket"], "edudata-backups")
        self.assertEqual(
            calls["client_kwargs"]["endpoint_url"],
            "https://example.r2.cloudflarestorage.com",
        )

    def test_missing_file_is_an_error(self):
        with override_settings(BACKUP_S3_BUCKET="bucket"):
            with self.assertRaises(RuntimeError):
                backups.upload_backup("/nonexistent/db.sqlite3")


class RestoreDrillTests(SimpleTestCase):
    """The drill restores into a temporary copy — never the live database."""

    def _command(self):
        command = backup_database.Command()
        output = StringIO()
        command.stdout = OutputWrapper(output)
        return command, output

    def test_drill_reads_a_real_copy(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "db-2026-12-05-0200.sqlite3"
            connection = sqlite3.connect(source)
            try:
                connection.execute("CREATE TABLE results_user (id integer primary key)")
                connection.execute("INSERT INTO results_user DEFAULT VALUES")
                connection.execute("CREATE TABLE results_school (id integer primary key)")
                connection.commit()
            finally:
                connection.close()

            command, output = self._command()
            command._restore_drill(source)
        text = output.getvalue()
        self.assertIn("Restore drill OK", text)
        self.assertIn("1 users", text)

    def test_corrupt_copy_fails_loudly(self):
        with TemporaryDirectory() as tmp:
            broken = Path(tmp) / "db-broken.sqlite3"
            broken.write_bytes(b"not a database")
            command, _ = self._command()
            with self.assertRaises((CommandError, sqlite3.DatabaseError)):
                command._restore_drill(broken)


class PostgresBackupTests(SimpleTestCase):
    """Railway runs PostgreSQL, where the SQLite backup found no file at all."""

    POSTGRES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": "railway",
            "USER": "postgres",
            "PASSWORD": "s3cret",
            "HOST": "postgres.railway.internal",
            "PORT": "5432",
        }
    }

    def test_postgres_is_detected(self):
        with override_settings(DATABASES=self.POSTGRES):
            self.assertTrue(pg_backup.is_postgres())
        self.assertFalse(
            pg_backup.is_postgres({"ENGINE": "django.db.backends.sqlite3"}))

    def test_connection_values_go_through_the_environment(self):
        with override_settings(DATABASES=self.POSTGRES):
            env = pg_backup.pg_env()
        self.assertEqual(env["PGHOST"], "postgres.railway.internal")
        self.assertEqual(env["PGDATABASE"], "railway")
        self.assertEqual(env["PGPASSWORD"], "s3cret")

    def test_missing_pg_dump_names_the_fix(self):
        with override_settings(DATABASES=self.POSTGRES), mock.patch(
                "results.pg_backup.shutil.which", return_value=None):
            with self.assertRaises(CommandError) as caught:
                pg_backup.dump_database(Path("/tmp/never-written.dump"))
        self.assertIn("pg_dump is not installed", str(caught.exception))
