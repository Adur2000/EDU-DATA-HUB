"""Test runner that keeps the test database between runs.

The test database lives at ``.test_db.sqlite3`` (see ``TEST['NAME']`` in
settings). Reusing it skips rebuilding the schema and reapplying every
migration on each test run. Delete that file to force a clean rebuild.
"""

from django.test.runner import DiscoverRunner


class ReusableTestRunner(DiscoverRunner):
    """DiscoverRunner that always reuses the test database when present."""

    def __init__(self, *args, **kwargs):
        kwargs["keepdb"] = True
        super().__init__(*args, **kwargs)
