"""Seed the Education News Centre with the standard Kenyan education beats.

The categories are ordinary editable rows (NewsCategory) — this only gives a
fresh install the recommended starting set. Re-running is harmless: rows are
matched by slug and left alone.
"""
from django.db import migrations
from django.utils.text import slugify

DEFAULT_CATEGORIES = [
    ("Ministry of Education", "National education ministry news, directives and announcements."),
    ("KNEC and National Examinations", "Examination registration, timetables, results and KNEC notices."),
    ("TSC and Teachers' Affairs", "Teachers Service Commission circulars, recruitment and career matters."),
    ("CBC and Curriculum", "Competency-Based Curriculum design, materials and classroom practice."),
    ("Senior School and Competency-Based Education", "Senior School pathways, Grade 10 placement and CBE transition."),
    ("School Administration and Leadership", "Management, governance and day-to-day school leadership."),
    ("Education Policy and Government Circulars", "Policy shifts and official circulars affecting schools."),
    ("Scholarships, Bursaries and Funding", "Bursaries, scholarships, capitation and funding opportunities."),
    ("Teacher Training and Professional Development", "CPD, training colleges, certification and upskilling."),
    ("Education Technology and AI", "EdTech tools, digital learning and AI in education."),
    ("School Events and Competitions", "Sports, science fairs, cultural events and competitions."),
    ("Research and Education Insights", "Studies, data and evidence shaping education practice."),
    ("International Education News", "Education developments beyond Kenya's borders."),
    ("General Education News", "Everything else worth an educator's attention."),
]


def seed_categories(apps, schema_editor):
    NewsCategory = apps.get_model("module_communication", "NewsCategory")
    for order, (name, description) in enumerate(DEFAULT_CATEGORIES, start=1):
        slug = slugify(name)
        if NewsCategory.objects.filter(slug=slug).exists():
            continue
        NewsCategory.objects.create(
            name=name, slug=slug, description=description,
            is_active=True, sort_order=order,
        )


def drop_seeded_categories(apps, schema_editor):
    """Reverse: remove exactly the rows this migration created."""
    NewsCategory = apps.get_model("module_communication", "NewsCategory")
    slugs = [slugify(name) for name, _ in DEFAULT_CATEGORIES]
    NewsCategory.objects.filter(slug__in=slugs, articles__isnull=True).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("module_communication", "0005_newscategory_newsarticle_newseditor_newsread_and_more"),
    ]

    operations = [
        migrations.RunPython(seed_categories, drop_seeded_categories),
    ]
