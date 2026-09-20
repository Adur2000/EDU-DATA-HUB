from django.db import migrations


def fix_published_visibility(apps, schema_editor):
    """Publishing must expose articles to schools.

    Earlier code set status='published' without ever setting
    visible_to_schools=True, so school admins saw nothing. Repair those rows
    (published + hidden -> published + visible).
    """
    DocumentationArticle = apps.get_model("module_documentation", "DocumentationArticle")
    DocumentationArticle.objects.filter(
        status="published", visible_to_schools=False
    ).update(visible_to_schools=True)


def reverse_noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("module_documentation", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(fix_published_visibility, reverse_noop),
    ]
