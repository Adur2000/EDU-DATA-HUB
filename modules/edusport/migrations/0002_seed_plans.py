"""Seed the EduSport commercial plans.

Plan feature lists are snapshotted here on purpose: the migration must not
depend on application code that may change later.
"""
from django.db import migrations

STARTER = ["workspace", "org_profile", "members", "branding", "settings",
           "clubs", "teams", "matches", "reports"]
PROFESSIONAL = ["workspace", "org_profile", "members", "branding", "settings",
                "clubs", "teams", "athletes", "competitions", "matches",
                "officials", "certificates", "reports", "exports"]
LEAGUE = ["workspace", "org_profile", "members", "branding", "settings",
          "clubs", "teams", "athletes", "competitions", "matches", "officials",
          "disciplinary", "transfers", "certificates", "reports", "exports",
          "public_portal"]
FEDERATION = ["workspace", "org_profile", "members", "branding", "settings",
              "clubs", "teams", "athletes", "competitions", "matches", "officials",
              "disciplinary", "transfers", "certificates", "finance", "sponsorship",
              "reports", "exports", "public_portal", "api"]
ENTERPRISE = FEDERATION + ["sponsorship"]

PLANS = [
    dict(slug="starter", name="Starter", tier="starter", sort_order=1,
         description="Clubs and small academies running teams, fixtures and reports.",
         monthly_price=2500, annual_price=25000, athlete_limit=300, club_limit=10,
         competition_limit=3, storage_mb=2048, features=STARTER),
    dict(slug="professional", name="Professional", tier="professional", sort_order=2,
         description="Clubs and school programmes with competitions, officials and certificates.",
         monthly_price=9500, annual_price=95000, athlete_limit=2500, club_limit=60,
         competition_limit=20, storage_mb=10240, features=PROFESSIONAL),
    dict(slug="league", name="League", tier="league", sort_order=3,
         description="League administration: seasons, divisions, discipline and a public portal.",
         monthly_price=24000, annual_price=240000, athlete_limit=15000, club_limit=200,
         competition_limit=60, storage_mb=51200, features=LEAGUE),
    dict(slug="federation", name="Federation", tier="federation", sort_order=4,
         description="National and continental bodies: finance, sponsorship, exports and API access.",
         monthly_price=75000, annual_price=750000, athlete_limit=0, club_limit=0,
         competition_limit=0, storage_mb=0, features=FEDERATION),
    dict(slug="enterprise", name="Enterprise", tier="enterprise", sort_order=5,
         description="Custom agreement, unlimited scale and dedicated support.",
         monthly_price=0, annual_price=0, athlete_limit=0, club_limit=0,
         competition_limit=0, storage_mb=0, features=ENTERPRISE),
]


def seed(apps, schema_editor):
    Plan = apps.get_model("edusport", "OrganisationPlan")
    for data in PLANS:
        Plan.objects.update_or_create(slug=data["slug"], defaults=data)


def unseed(apps, schema_editor):
    Plan = apps.get_model("edusport", "OrganisationPlan")
    Plan.objects.filter(slug__in=[plan["slug"] for plan in PLANS]).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("edusport", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(seed, unseed),
    ]
