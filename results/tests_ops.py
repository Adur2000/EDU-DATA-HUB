"""Operational tests: readiness signals, deploy checks, login throttling and
off-site backups.

These cover the things that fail silently in production — a mailer that only
prints to the log, an empty ADMINS list, an unlocked portal login, a backup
that never leaves the container.
"""
import io
import sqlite3
import sys
import tarfile
from datetime import timedelta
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
from django.utils import timezone

from results import backups, login_throttle, pg_backup
from results.management.commands import backup_database
from results.models import BackupLog, School, StaffRecord, Student, Teacher, User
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


class VerifyBackupCommandTests(TestCase):
    """`verify_backup` must prove the copy is in the bucket, or say why not."""

    KEY = "db/db-2026-12-13-0200.dump"

    def _run(self, fake, **options):
        out = StringIO()
        with override_settings(
            BACKUP_S3_BUCKET="edudatahub",
            BACKUP_S3_PREFIX="db",
            BACKUP_S3_ENDPOINT_URL="https://acc.r2.cloudflarestorage.com",
            BACKUP_S3_REGION="auto",
        ), mock.patch.dict(
            sys.modules, {"boto3": SimpleNamespace(client=lambda *a, **k: fake)}
        ):
            call_command("verify_backup", stdout=out, **options)
        return out.getvalue()

    @staticmethod
    def _fake(size=2048, age_hours=2, body=b"PGDMP\x01\x0e\x00\x07"):
        stamp = timezone.now() - timedelta(hours=age_hours)

        class Fake:
            def list_objects_v2(self, Bucket, Prefix=""):
                return {"Contents": [{"Key": VerifyBackupCommandTests.KEY,
                                      "LastModified": stamp}]}

            def head_object(self, Bucket, Key):
                return {"ContentLength": size, "LastModified": stamp}

            def get_object(self, Bucket, Key, Range=None):
                return {"Body": io.BytesIO(body)}

        return Fake()

    @override_settings(BACKUP_S3_BUCKET="")
    def test_no_bucket_is_refused_with_the_variable_names(self):
        out = StringIO()
        with self.assertRaises(CommandError) as caught:
            call_command("verify_backup", stdout=out)
        self.assertIn("BACKUP_S3_BUCKET", str(caught.exception))

    def test_a_fresh_readable_copy_is_reported(self):
        BackupLog.objects.create(
            filename=f"backups/{Path(self.KEY).name}",
            size_bytes=2048, status="success")
        text = self._run(self._fake())
        self.assertIn(f"Key:      {self.KEY}", text)
        self.assertIn("header ok", text)
        self.assertIn("matches the success row", text)
        self.assertIn("Off-site backup present", text)

    def test_an_empty_bucket_names_the_next_step(self):
        fake = self._fake()
        fake.list_objects_v2 = lambda **kwargs: {"Contents": []}
        with self.assertRaises(CommandError) as caught:
            self._run(fake)
        self.assertIn("No backup is in bucket", str(caught.exception))

    def test_a_stale_copy_fails_the_check(self):
        with self.assertRaises(CommandError) as caught:
            self._run(self._fake(age_hours=40), max_age_hours=30)
        self.assertIn("nightly job did not run", str(caught.exception))

    def test_a_cut_off_copy_is_not_called_a_backup(self):
        with self.assertRaises(CommandError) as caught:
            self._run(self._fake(body=b"not-a-dump"))
        self.assertIn("not a PostgreSQL", str(caught.exception))

    def test_a_size_that_disagrees_with_the_server_fails(self):
        BackupLog.objects.create(
            filename=f"backups/{Path(self.KEY).name}",
            size_bytes=999999, status="success")
        with self.assertRaises(CommandError) as caught:
            self._run(self._fake())
        self.assertIn("Size mismatch", str(caught.exception))


class SnapshotDataCommandTests(TestCase):
    """One snapshot must keep the database and the uploaded media together."""

    def test_snapshot_writes_database_backup_and_media_archive(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            dest = root / "backups"
            media = root / "media"
            (media / "profile_pics").mkdir(parents=True)
            sample = media / "profile_pics" / "sample.jpg"
            sample.write_bytes(b"fake-jpeg-bytes")

            out = StringIO()
            with override_settings(MEDIA_ROOT=str(media)):
                call_command(
                    "snapshot_data", dest=str(dest), no_upload=True,
                    stdout=out,
                )

            db_backups = list(dest.glob("db-*.sqlite3"))
            media_backups = list(dest.glob("media-*.tar.gz"))
            self.assertEqual(len(db_backups), 1)
            self.assertEqual(len(media_backups), 1)
            self.assertGreater(db_backups[0].stat().st_size, 0)
            with tarfile.open(media_backups[0], "r:gz") as tar:
                self.assertIn("media/profile_pics/sample.jpg", tar.getnames())
                restored = tar.extractfile("media/profile_pics/sample.jpg").read()
            self.assertEqual(restored, b"fake-jpeg-bytes")
            self.assertIn("Media snapshot created:", out.getvalue())


class PlaceholderPhotoCommandTests(TestCase):
    """Missing account photos get a placeholder without touching real files."""

    def test_missing_photos_get_placeholders_and_existing_files_stay(self):
        from PIL import Image

        with TemporaryDirectory() as tmp:
            media = Path(tmp)
            with override_settings(MEDIA_ROOT=str(media)):
                school = School.objects.create(name="Placeholder School")
                user = User.objects.create_user(
                    username="ph_user", password="x", first_name="Test",
                    last_name="User", image="profile_pics/missing.jpeg",
                )
                Teacher.objects.create(
                    school=school, full_name="Mr. Test Teacher",
                    photo="teacher_photos/missing.png",
                )
                Student.objects.create(
                    school=school, name="Test Student", student_id="PH1",
                    photo="student_photos/missing.jpg",
                )
                StaffRecord.objects.create(
                    school=school, name="Test Staff", role="Teacher",
                    photo="staff_photos/missing.jpeg",
                )
                real = media / "teacher_photos" / "real.jpg"
                real.parent.mkdir(parents=True)
                real.write_bytes(b"real-photo-bytes")
                Teacher.objects.create(
                    school=school, full_name="Real Teacher",
                    photo="teacher_photos/real.jpg",
                )

                out = StringIO()
                call_command("placeholder_photos", stdout=out)

                self.assertEqual(real.read_bytes(), b"real-photo-bytes")
                for rel in (
                    "profile_pics/missing.jpeg",
                    "teacher_photos/missing.png",
                    "student_photos/missing.jpg",
                    "staff_photos/missing.jpeg",
                ):
                    path = media / rel
                    self.assertTrue(path.is_file(), rel)
                    with Image.open(path) as picture:
                        picture.verify()
                self.assertEqual(user.image.name, "profile_pics/missing.jpeg")
                self.assertIn("Added 4 placeholder photo(s)", out.getvalue())

                out = StringIO()
                call_command("placeholder_photos", stdout=out)
                self.assertIn("no placeholders added", out.getvalue())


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
