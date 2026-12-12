"""Media storage choice and the disk-to-bucket copy command.

Uploads on a Railway container disk vanish on every redeploy. These checks
cover the two halves of the fix: which storage the settings pick, and the
command that copies pictures already on the disk into the bucket.
"""
import io
import shutil
import tempfile
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase, override_settings

from results.models import User
from srms.media_storage import bucket_name, storage_config


class MediaStorageConfigTests(TestCase):
    def test_no_bucket_keeps_the_disk(self):
        self.assertIsNone(storage_config({}))

    def test_a_bucket_moves_every_upload_to_it(self):
        config = storage_config({"MEDIA_S3_BUCKET": "school-media"})
        self.assertEqual(config["BACKEND"], "storages.backends.s3.S3Storage")
        options = config["OPTIONS"]
        self.assertEqual(options["bucket_name"], "school-media")
        self.assertFalse(options["file_overwrite"])
        self.assertTrue(options["querystring_auth"])
        self.assertEqual(options["location"], "media")

    def test_the_backup_endpoint_and_region_are_reused(self):
        config = storage_config({
            "MEDIA_S3_BUCKET": "school-media",
            "BACKUP_S3_ENDPOINT_URL": "https://acc.r2.cloudflarestorage.com",
        })
        options = config["OPTIONS"]
        self.assertEqual(options["endpoint_url"], "https://acc.r2.cloudflarestorage.com")
        self.assertEqual(options["region_name"], "auto")

    def test_a_public_bucket_gives_plain_links(self):
        config = storage_config({"MEDIA_S3_BUCKET": "b", "MEDIA_S3_PUBLIC": "yes"})
        options = config["OPTIONS"]
        self.assertFalse(options["querystring_auth"])
        self.assertEqual(options["default_acl"], "public-read")

    def test_the_backup_bucket_alone_does_not_take_the_pictures(self):
        self.assertEqual(bucket_name({"BACKUP_S3_BUCKET": "db-copies"}), "")


class UploadMediaCommandTests(TestCase):
    """The command copies old files; it never needs a real bucket."""

    def setUp(self):
        self.source = Path(tempfile.mkdtemp(prefix="media-src-"))
        self.target = Path(tempfile.mkdtemp(prefix="media-dst-"))

    def tearDown(self):
        shutil.rmtree(self.source, ignore_errors=True)
        shutil.rmtree(self.target, ignore_errors=True)

    def _bucket_settings(self, bucket="school-media"):
        return override_settings(
            MEDIA_ROOT=self.source,
            MEDIA_STORAGE_BUCKET=bucket,
            STORAGES={
                "default": {
                    "BACKEND": "django.core.files.storage.FileSystemStorage",
                    "OPTIONS": {"location": str(self.target)},
                },
                "staticfiles": {
                    "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
                },
            },
        )

    def _picture_on_disk(self):
        user = User.objects.create_user(username="media_pic_user", password="x")
        (self.source / "profile_pics").mkdir(parents=True, exist_ok=True)
        (self.source / "profile_pics" / "face.png").write_bytes(b"png-bytes")
        user.image = "profile_pics/face.png"
        user.save(update_fields=["image"])
        return user

    def test_a_picture_on_the_disk_is_copied_to_the_bucket(self):
        self._picture_on_disk()
        with self._bucket_settings():
            call_command("upload_media", stdout=io.StringIO())
        copied = self.target / "profile_pics" / "face.png"
        self.assertTrue(copied.is_file())
        self.assertEqual(copied.read_bytes(), b"png-bytes")

    def test_a_second_run_skips_what_the_bucket_already_holds(self):
        self._picture_on_disk()
        with self._bucket_settings():
            call_command("upload_media", stdout=io.StringIO())
            out = io.StringIO()
            call_command("upload_media", stdout=out)
        self.assertIn("skipped 1 already in the bucket", out.getvalue())

    def test_without_a_bucket_nothing_is_copied(self):
        self._picture_on_disk()
        with override_settings(MEDIA_ROOT=self.source, MEDIA_STORAGE_BUCKET=""):
            out = io.StringIO()
            call_command("upload_media", stdout=out)
        self.assertIn("MEDIA_S3_BUCKET is not set", out.getvalue())
        self.assertFalse(any(self.target.rglob("*.png")))
