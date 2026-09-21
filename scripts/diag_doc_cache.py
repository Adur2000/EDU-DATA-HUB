"""Diagnostic: documentation published-articles cache under the test runner.

Run with:  uv run python scripts/diag_doc_cache.py
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import django  # noqa: E402

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")
django.setup()

from django.test.utils import setup_test_environment  # noqa: E402

setup_test_environment()

from django.test.runner import DiscoverRunner  # noqa: E402

DiscoverRunner(verbosity=0).setup_databases()

from django.core.cache import cache  # noqa: E402

from modules.documentation.views import _published_articles, published_by_module  # noqa: E402
from modules.documentation.models import DocumentationArticle  # noqa: E402

DocumentationArticle.objects.create(title="Taking attendance", slug="taking-attendance",
                                    module="attendance", content="x",
                                    status="published", visible_to_schools=True)
print("raw query:", _published_articles().count())
print("cached fn:", len(published_by_module()))
cached = cache.get("docpub:all")
print("cache key docpub:all ->", type(cached).__name__, len(cached or []))
