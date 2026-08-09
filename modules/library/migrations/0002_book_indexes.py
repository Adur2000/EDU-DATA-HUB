from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("module_library", "0001_initial"),
    ]

    operations = [
        migrations.AddIndex(
            model_name="book",
            index=models.Index(fields=["school", "title"], name="module_libr_school__6941db_idx"),
        ),
        migrations.AddIndex(
            model_name="book",
            index=models.Index(fields=["school", "isbn"], name="module_libr_school__f60bae_idx"),
        ),
        migrations.AddIndex(
            model_name="book",
            index=models.Index(fields=["school", "category"], name="module_libr_school__59dc98_idx"),
        ),
    ]