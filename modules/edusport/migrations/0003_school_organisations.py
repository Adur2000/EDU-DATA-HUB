"""Give every existing school its EduSport organisation and link.

Nothing is removed and no school data is rewritten: the migration only creates
one tenant per school (branding, settings, trial subscription) plus the link
that the activation flow later verifies. Reversible: the reverse deletes the
tenants it created (identified by their school link).
"""
from datetime import timedelta

from django.db import migrations
from django.utils import timezone
from django.utils.text import slugify


def create_school_tenants(apps, schema_editor):
    School = apps.get_model("results", "School")
    Organisation = apps.get_model("edusport", "SportsOrganisation")
    Link = apps.get_model("edusport", "SportsOrganisationSchoolLink")
    Branding = apps.get_model("edusport", "SportsOrganisationBranding")
    Settings = apps.get_model("edusport", "SportsOrganisationSettings")
    Subscription = apps.get_model("edusport", "SportsOrganisationSubscription")
    Plan = apps.get_model("edusport", "OrganisationPlan")

    starter = Plan.objects.filter(slug="starter").first()
    today = timezone.localdate()

    for school in School.objects.all():
        if Link.objects.filter(school_id=school.pk).exists():
            continue
        base = f"{slugify(school.name)[:60] or 'school'}-{school.pk}"
        slug, index = base, 2
        while Organisation.objects.filter(slug=slug).exists():
            slug = f"{base}-{index}"[:80]
            index += 1
        organisation = Organisation.objects.create(
            name=school.name,
            slug=slug,
            org_type="school",
            status="trial",
            country="KE",
            currency="KES",
            created_at=timezone.now(),
            updated_at=timezone.now(),
        )
        Branding.objects.create(
            organisation=organisation,
            display_name=school.name,
            contact_email=getattr(school, "email", "") or "",
        )
        Settings.objects.create(organisation=organisation)
        Subscription.objects.create(
            organisation=organisation,
            plan=starter,
            status="trialing",
            trial_ends_at=timezone.now() + timedelta(days=(starter.trial_days if starter else 14)),
            current_period_start=today,
        )
        Link.objects.create(school_id=school.pk, organisation=organisation)


def remove_school_tenants(apps, schema_editor):
    Link = apps.get_model("edusport", "SportsOrganisationSchoolLink")
    Organisation = apps.get_model("edusport", "SportsOrganisation")
    organisation_ids = list(Link.objects.values_list("organisation_id", flat=True))
    Link.objects.filter(organisation_id__in=organisation_ids).delete()
    Organisation.objects.filter(pk__in=organisation_ids).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("results", "0088_tuitionroomassessment_duration_minutes_and_more"),
        ("edusport", "0002_seed_plans"),
    ]

    operations = [
        migrations.RunPython(create_school_tenants, remove_school_tenants),
    ]
