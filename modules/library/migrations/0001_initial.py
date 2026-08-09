from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone


class Migration(migrations.Migration):
    initial = True
    dependencies = [
        ("results", "0037_tuition_assessment_time_nullable"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="LibraryAuthor",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=180)),
                ("school", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="library_authors", to="results.school")),
            ],
            options={"ordering": ["name"]},
        ),
        migrations.CreateModel(
            name="LibraryCategory",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=80)),
                ("school", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="library_categories", to="results.school")),
            ],
            options={"ordering": ["name"]},
        ),
        migrations.CreateModel(
            name="LibraryPublisher",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=180)),
                ("school", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="library_publishers", to="results.school")),
            ],
            options={"ordering": ["name"]},
        ),
        migrations.CreateModel(
            name="Book",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("title", models.CharField(max_length=255)),
                ("isbn", models.CharField(blank=True, max_length=20)),
                ("publication_year", models.PositiveSmallIntegerField(blank=True, null=True)),
                ("category", models.CharField(choices=[("fiction", "Fiction"), ("non_fiction", "Non-fiction"), ("reference", "Reference"), ("textbook", "Textbook")], default="non_fiction", max_length=20)),
                ("subject", models.CharField(blank=True, max_length=120)),
                ("language", models.CharField(default="English", max_length=60)),
                ("description", models.TextField(blank=True)),
                ("cover_url", models.URLField(blank=True)),
                ("preview_url", models.URLField(blank=True)),
                ("google_books_id", models.CharField(blank=True, max_length=80)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("author", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="books", to="module_library.libraryauthor")),
                ("publisher", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="books", to="module_library.librarypublisher")),
                ("school", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="library_books", to="results.school")),
            ],
            options={"ordering": ["-created_at", "title"]},
        ),
        migrations.CreateModel(
            name="BookCopy",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("barcode", models.CharField(max_length=80, unique=True)),
                ("status", models.CharField(choices=[("available", "Available"), ("borrowed", "Borrowed"), ("reserved", "Reserved"), ("lost", "Lost"), ("under_maintenance", "Under maintenance")], default="available", max_length=24)),
                ("section", models.CharField(blank=True, help_text="Library section or room", max_length=80)),
                ("shelf", models.CharField(blank=True, max_length=80)),
                ("acquired_on", models.DateField(blank=True, null=True)),
                ("notes", models.TextField(blank=True)),
                ("book", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="copies", to="module_library.book")),
            ],
            options={"ordering": ["book__title", "barcode"]},
        ),
        migrations.CreateModel(
            name="BookReview",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("rating", models.PositiveSmallIntegerField()),
                ("review", models.TextField()),
                ("approved", models.BooleanField(default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("book", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="reviews", to="module_library.book")),
                ("student", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="library_reviews", to="results.student")),
            ],
            options={"ordering": ["-created_at"]},
        ),
        migrations.CreateModel(
            name="BookLoan",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("borrowed_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("due_date", models.DateField(blank=True, null=True)),
                ("returned_at", models.DateTimeField(blank=True, null=True)),
                ("status", models.CharField(choices=[("borrowed", "Borrowed"), ("returned", "Returned")], default="borrowed", max_length=12)),
                ("notes", models.TextField(blank=True)),
                ("copy", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="loans", to="module_library.bookcopy")),
                ("issued_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to=settings.AUTH_USER_MODEL)),
                ("school", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="library_loans", to="results.school")),
                ("student", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="library_loans", to="results.student")),
            ],
            options={"ordering": ["-borrowed_at"]},
        ),
        migrations.AddConstraint(model_name="libraryauthor", constraint=models.UniqueConstraint(fields=("school", "name"), name="unique_library_author_per_school")),
        migrations.AddConstraint(model_name="librarycategory", constraint=models.UniqueConstraint(fields=("school", "name"), name="unique_library_category_per_school")),
        migrations.AddConstraint(model_name="librarypublisher", constraint=models.UniqueConstraint(fields=("school", "name"), name="unique_library_publisher_per_school")),
        migrations.AddConstraint(model_name="bookloan", constraint=models.UniqueConstraint(condition=models.Q(("status", "borrowed")), fields=("copy",), name="one_active_loan_per_library_copy")),
        migrations.AddConstraint(model_name="bookreview", constraint=models.UniqueConstraint(fields=("book", "student"), name="one_library_review_per_student_book")),
        migrations.AddConstraint(model_name="bookreview", constraint=models.CheckConstraint(condition=models.Q(("rating__gte", 1), ("rating__lte", 5)), name="library_rating_1_to_5")),
    ]