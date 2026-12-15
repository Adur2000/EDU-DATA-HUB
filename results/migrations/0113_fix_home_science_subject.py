from django.db import migrations


def _home_science_subject(Subject, school_id):
    subject = Subject.objects.filter(
        school_id=school_id, name__iexact="Home Science"
    ).first()
    if subject:
        return subject
    return Subject.objects.create(school_id=school_id, name="Home Science")


def _is_home_science(title):
    text = (title or "").lower()
    return "home science" in text or "homescience" in text


def fix_home_science_subjects(apps, schema_editor):
    Subject = apps.get_model("results", "Subject")
    SchemeOfWork = apps.get_model("module_curriculum", "SchemeOfWork")
    SchemeAdoption = apps.get_model("module_curriculum", "SchemeAdoption")
    LessonPlan = apps.get_model("module_curriculum", "LessonPlan")

    for scheme in SchemeOfWork.objects.filter(
        title__icontains="home"
    ).select_related("subject"):
        if not _is_home_science(scheme.title):
            continue
        if scheme.subject and "home" in (scheme.subject.name or "").lower():
            continue

        school_id = scheme.school_id
        if school_id is None:
            adoption = SchemeAdoption.objects.filter(
                source_scheme_id=scheme.pk
            ).first()
            if not adoption:
                continue
            school_id = adoption.school_id

        scheme.subject_id = _home_science_subject(Subject, school_id).pk
        scheme.save(update_fields=["subject"])

    for lesson in LessonPlan.objects.filter(
        title__icontains="home"
    ).select_related("subject"):
        if not _is_home_science(lesson.title):
            continue
        if lesson.subject and "home" in (lesson.subject.name or "").lower():
            continue

        lesson.subject_id = _home_science_subject(
            Subject, lesson.school_id
        ).pk
        lesson.save(update_fields=["subject"])


class Migration(migrations.Migration):

    dependencies = [
        ("results", "0112_fee_transfer_in_alter_fee_payment_method"),
        ("module_curriculum", "0014_alter_schemeofwork_lessons_per_week"),
    ]

    operations = [
        migrations.RunPython(fix_home_science_subjects, migrations.RunPython.noop),
    ]
