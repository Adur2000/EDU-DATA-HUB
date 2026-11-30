"""Module 7: Co-Curricular & Sports Management.

FK conventions (docs/ARCHITECTURE.md):
- Every per-school table has school = FK("results.School", CASCADE)
- User refs use settings.AUTH_USER_MODEL with SET_NULL, null=True
- Student / Teacher refs point at results models
"""
from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone

#: Kept in step with ``modules.sports.registry.SPORTS`` — the registry owns
#: rules, this list is what the database stores and forms display.
SPORT_CHOICES = [
    ("football", "Football"),
    ("basketball", "Basketball"),
    ("rugby", "Rugby"),
    ("athletics", "Athletics"),
    ("volleyball", "Volleyball"),
    ("swimming", "Swimming"),
    ("handball", "Handball"),
    ("netball", "Netball"),
    ("hockey", "Hockey"),
    ("cricket", "Cricket"),
    ("tennis", "Tennis"),
    ("badminton", "Badminton"),
    ("table_tennis", "Table tennis"),
    ("chess", "Chess"),
    ("baseball", "Baseball"),
    ("softball", "Softball"),
    ("cycling", "Cycling"),
    ("gymnastics", "Gymnastics"),
    ("martial_arts", "Martial arts"),
    ("boxing", "Boxing"),
    ("wrestling", "Wrestling"),
    ("other", "Other"),
]
AGE_GROUP_CHOICES = [("U14", "U14"), ("U16", "U16"), ("U19", "U19"), ("open", "Open")]
GENDER_CHOICES = [("boys", "Boys"), ("girls", "Girls"), ("mixed", "Mixed")]


class OrganisationScoped(models.Model):
    """Links an engine record to the EduSport tenant that owns it.

    ``school`` stays the source of truth for school tenancy (every existing
    query and permission keeps working); ``organisation`` adds the platform
    layer so standalone organisations and school workspaces share one engine.
    New rows inherit the organisation from their school automatically, so a
    create path can never forget to stamp it.
    """

    organisation = models.ForeignKey(
        "edusport.SportsOrganisation", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="+", db_index=True,
        help_text="EduSport tenant that owns this record.",
    )

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if self.organisation_id is None and self.school_id:
            from modules.edusport.services import organisation_for_school

            self.organisation = organisation_for_school(self.school)
        super().save(*args, **kwargs)


# =========================================================
# SPORTS TEAMS
# =========================================================
class SportTeam(OrganisationScoped):
    #: Null for a standalone club or federation that is not attached to a school.
    school = models.ForeignKey("results.School", on_delete=models.CASCADE, null=True,
                               blank=True, related_name="sports_teams")
    name = models.CharField(max_length=120)
    sport = models.CharField(max_length=20, choices=SPORT_CHOICES)
    age_group = models.CharField(max_length=10, choices=AGE_GROUP_CHOICES, default="open")
    gender = models.CharField(max_length=10, choices=GENDER_CHOICES, default="mixed")
    coach = models.ForeignKey("results.Teacher", on_delete=models.SET_NULL, null=True, blank=True,
                              related_name="sports_teams")
    season = models.CharField(max_length=20, default="2026")
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["sport", "name"]
        indexes = [
            models.Index(fields=["school", "sport", "name"], name="sports_team_school_idx"),
        ]
        constraints = [
            models.UniqueConstraint(fields=["school", "name"], name="unique_sports_team_per_school"),
        ]

    def __str__(self):
        return f"{self.name} ({self.get_sport_display()})"

    @property
    def roster_count(self):
        return self.members.filter(status="active").count()

    def completed_matches(self):
        return self.matches.filter(status="completed")

    @property
    def played(self):
        return self.completed_matches().count()

    @property
    def wins(self):
        return sum(1 for m in self.completed_matches() if m.home_score is not None and m.home_score > (m.away_score or 0))

    @property
    def losses(self):
        return sum(1 for m in self.completed_matches() if m.home_score is not None and m.home_score < (m.away_score or 0))

    @property
    def draws(self):
        return sum(1 for m in self.completed_matches()
                   if m.home_score is not None and m.home_score == (m.away_score or 0))

    @property
    def points(self):
        return self.wins * 3 + self.draws

    @property
    def goals_for(self):
        return sum(m.home_score or 0 for m in self.completed_matches())

    @property
    def goals_against(self):
        return sum(m.away_score or 0 for m in self.completed_matches())


class TeamMember(models.Model):
    POSITION_CHOICES = [
        ("goalkeeper", "Goalkeeper"), ("defender", "Defender"), ("midfielder", "Midfielder"),
        ("forward", "Forward"), ("captain", "Captain"), ("general", "General member"),
    ]
    STATUS_CHOICES = [("active", "Active"), ("inactive", "Inactive")]

    team = models.ForeignKey(SportTeam, on_delete=models.CASCADE, related_name="members")
    student = models.ForeignKey("results.Student", on_delete=models.CASCADE, related_name="sports_memberships")
    position = models.CharField(max_length=20, choices=POSITION_CHOICES, default="general")
    jersey_number = models.PositiveSmallIntegerField(null=True, blank=True)
    height_cm = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True,
                                    validators=[MinValueValidator(80), MaxValueValidator(250)])
    weight_kg = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True,
                                    validators=[MinValueValidator(20), MaxValueValidator(200)])
    is_captain = models.BooleanField(default=False)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default="active")
    joined_at = models.DateField(default=timezone.localdate)

    class Meta:
        ordering = ["-is_captain", "student__name"]
        indexes = [
            models.Index(fields=["student"], name="sports_member_student_idx"),
        ]
        constraints = [
            models.UniqueConstraint(fields=["team", "student"], name="unique_sports_team_member"),
        ]

    def __str__(self):
        return f"{self.student.name} · {self.team.name}"


class Match(OrganisationScoped):
    MATCH_TYPE_CHOICES = [("friendly", "Friendly"), ("league", "League"), ("tournament", "Tournament")]
    STATUS_CHOICES = [("scheduled", "Scheduled"), ("live", "Live"), ("completed", "Completed"),
                      ("cancelled", "Cancelled")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, null=True,
                               blank=True, related_name="sports_matches")
    team = models.ForeignKey(SportTeam, on_delete=models.CASCADE, related_name="matches")
    opponent = models.CharField(max_length=120)
    tournament = models.ForeignKey("Tournament", on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="matches")
    date = models.DateField()
    time = models.TimeField(null=True, blank=True)
    venue = models.CharField(max_length=120, blank=True)
    match_type = models.CharField(max_length=12, choices=MATCH_TYPE_CHOICES, default="friendly")
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default="scheduled")
    home_score = models.PositiveSmallIntegerField(null=True, blank=True)
    away_score = models.PositiveSmallIntegerField(null=True, blank=True)
    mom = models.ForeignKey(TeamMember, on_delete=models.SET_NULL, null=True, blank=True,
                            related_name="mom_matches", verbose_name="Man of the match")
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["date", "time"]
        indexes = [
            models.Index(fields=["school", "date"], name="sports_match_school_date_idx"),
        ]

    def __str__(self):
        return f"{self.team.name} vs {self.opponent} ({self.date})"

    @property
    def result(self):
        if self.status == "completed" and self.home_score is not None and self.away_score is not None:
            if self.home_score > self.away_score:
                return "Win"
            if self.home_score < self.away_score:
                return "Loss"
            return "Draw"
        return ""


class MatchLineup(models.Model):
    match = models.ForeignKey(Match, on_delete=models.CASCADE, related_name="lineup")
    member = models.ForeignKey(TeamMember, on_delete=models.CASCADE, related_name="appearances")
    minutes_played = models.PositiveSmallIntegerField(default=0)
    #: True for the starting eleven, False for a substitute who came on.
    is_starter = models.BooleanField(default=False)
    #: Shirt number worn in this match (copied from the squad plan at publish).
    shirt_number = models.PositiveSmallIntegerField(null=True, blank=True)

    class Meta:
        ordering = ["-is_starter", "member__student__name"]
        constraints = [models.UniqueConstraint(fields=["match", "member"], name="unique_match_lineup")]

    def __str__(self):
        return f"{self.member.student.name} · {self.match}"


class MatchEvent(models.Model):
    EVENT_TYPE_CHOICES = [("goal", "Goal"), ("assist", "Assist"), ("yellow_card", "Yellow card"),
                          ("red_card", "Red card"), ("own_goal", "Own goal")]

    match = models.ForeignKey(Match, on_delete=models.CASCADE, related_name="events")
    member = models.ForeignKey(TeamMember, on_delete=models.CASCADE, related_name="match_events")
    event_type = models.CharField(max_length=12, choices=EVENT_TYPE_CHOICES)
    minute = models.PositiveSmallIntegerField(null=True, blank=True)
    notes = models.CharField(max_length=160, blank=True)

    class Meta:
        ordering = ["minute"]

    def __str__(self):
        return f"{self.get_event_type_display()} · {self.member.student.name}"


# =========================================================
# MATCHDAY SQUAD PLANNING
# =========================================================
SQUAD_STATUS_CHOICES = [
    ("draft", "Draft"),
    ("review", "Ready for review"),
    ("confirmed", "Confirmed"),
    ("locked", "Matchday locked"),
]

AVAILABILITY_CHOICES = [
    ("available", "Available"),
    ("injured", "Injured"),
    ("suspended", "Suspended"),
    ("unavailable", "Unavailable"),
    ("pending", "Pending confirmation"),
]

FORMATION_CHOICES = [
    ("4-3-3", "4-3-3"),
    ("4-4-2", "4-4-2"),
    ("4-2-3-1", "4-2-3-1"),
    ("3-5-2", "3-5-2"),
    ("3-4-3", "3-4-3"),
    ("custom", "Custom shape"),
]


class MatchSquad(models.Model):
    """A planned squad for one fixture.

    This is *planning* data — the official record still lives in
    :class:`MatchLineup` / :class:`MatchEvent`, which publishing copies into.
    """

    match = models.OneToOneField(Match, on_delete=models.CASCADE, related_name="squad")
    formation = models.CharField(max_length=12, choices=FORMATION_CHOICES, default="4-3-3")
    status = models.CharField(max_length=12, choices=SQUAD_STATUS_CHOICES, default="draft")
    captain = models.ForeignKey(TeamMember, on_delete=models.SET_NULL, null=True, blank=True,
                                related_name="captained_squads")
    notes = models.TextField(blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    published_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                     null=True, blank=True, related_name="+")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name="+")
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self):
        return f"Squad · {self.match}"

    @property
    def starting(self):
        return [player for player in self.players.all() if player.role == "xi"]

    @property
    def bench(self):
        return [player for player in self.players.all() if player.role == "sub"]

    @property
    def is_locked(self):
        return self.status == "locked"


class MatchSquadPlayer(models.Model):
    """One player in a planned squad, with match-specific availability."""

    ROLE_CHOICES = [("xi", "Starting XI"), ("sub", "Substitute")]

    squad = models.ForeignKey(MatchSquad, on_delete=models.CASCADE, related_name="players")
    member = models.ForeignKey(TeamMember, on_delete=models.CASCADE, related_name="squad_plans")
    role = models.CharField(max_length=4, choices=ROLE_CHOICES, default="xi")
    #: Pitch slot code from ``matchday.FORMATIONS`` (GK, LB, CM…).
    slot = models.CharField(max_length=8, blank=True)
    availability = models.CharField(max_length=12, choices=AVAILABILITY_CHOICES, default="available")
    #: Short operational note ("late fitness test"). Never medical detail.
    note = models.CharField(max_length=120, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["role", "slot", "member__jersey_number"]
        constraints = [
            models.UniqueConstraint(fields=["squad", "member"], name="unique_squad_player"),
            models.UniqueConstraint(fields=["squad", "slot"], name="unique_squad_slot",
                                    condition=~models.Q(slot="")),
        ]

    def __str__(self):
        return f"{self.member.student.name} · {self.get_role_display()}"


class TeamPhoto(models.Model):
    team = models.ForeignKey(SportTeam, on_delete=models.CASCADE, related_name="photos")
    image = models.ImageField(upload_to="sports/teams/")
    caption = models.CharField(max_length=200, blank=True)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Photo for {self.team.name}"


# =========================================================
# CLUBS & SOCIETIES
# =========================================================
class Club(OrganisationScoped):
    CLUB_TYPE_CHOICES = [("academic", "Academic"), ("arts", "Arts"), ("social", "Social")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, null=True,
                               blank=True, related_name="sports_clubs")
    name = models.CharField(max_length=120)
    club_type = models.CharField(max_length=12, choices=CLUB_TYPE_CHOICES)
    category = models.CharField(max_length=60, blank=True,
                                help_text="e.g. Debate, Science, Music, Drama, Rotary, Environmental")
    description = models.TextField(blank=True)
    patron_teacher = models.ForeignKey("results.Teacher", on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name="patron_clubs")
    meeting_day = models.CharField(max_length=20, blank=True)
    meeting_time = models.TimeField(null=True, blank=True)
    meeting_venue = models.CharField(max_length=120, blank=True)
    capacity = models.PositiveIntegerField(default=30)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["school", "name"], name="unique_club_per_school")]

    def __str__(self):
        return self.name

    @property
    def member_count(self):
        return self.members.filter(status="active").count()

    @property
    def waiting_count(self):
        return self.members.filter(status="waiting").count()

    @property
    def budget_balance(self):
        from django.db.models import Sum
        allocations = self.budget.filter(category="allocation").aggregate(t=Sum("amount"))["t"] or 0
        expenses = self.budget.filter(category="expense").aggregate(t=Sum("amount"))["t"] or 0
        return allocations - expenses


class ClubMember(models.Model):
    ROLE_CHOICES = [("member", "Member"), ("leader", "Leader"), ("secretary", "Secretary")]
    STATUS_CHOICES = [("active", "Active"), ("waiting", "Waitlist")]

    club = models.ForeignKey(Club, on_delete=models.CASCADE, related_name="members")
    student = models.ForeignKey("results.Student", on_delete=models.CASCADE, related_name="club_memberships")
    role = models.CharField(max_length=12, choices=ROLE_CHOICES, default="member")
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default="active")
    joined_at = models.DateField(default=timezone.localdate)

    class Meta:
        ordering = ["status", "student__name"]
        constraints = [models.UniqueConstraint(fields=["club", "student"], name="unique_club_member")]

    def __str__(self):
        return f"{self.student.name} · {self.club.name}"


class ClubMeeting(models.Model):
    club = models.ForeignKey(Club, on_delete=models.CASCADE, related_name="meetings")
    date = models.DateField()
    time = models.TimeField(null=True, blank=True)
    venue = models.CharField(max_length=120, blank=True)
    agenda = models.TextField(blank=True)
    minutes = models.TextField(blank=True, help_text="Minutes of the meeting")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date"]

    def __str__(self):
        return f"{self.club.name} meeting · {self.date}"

    @property
    def attendance_count(self):
        return self.attendance.filter(present=True).count()


class ClubAttendance(models.Model):
    meeting = models.ForeignKey(ClubMeeting, on_delete=models.CASCADE, related_name="attendance")
    student = models.ForeignKey("results.Student", on_delete=models.CASCADE, related_name="club_attendance")
    present = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["meeting", "student"], name="unique_club_attendance")]

    def __str__(self):
        return f"{self.student.name} · {self.present}"


class ClubActivity(models.Model):
    ACTIVITY_TYPE_CHOICES = [("meeting", "Meeting"), ("event", "Event"), ("competition", "Competition"),
                             ("achievement", "Achievement")]

    club = models.ForeignKey(Club, on_delete=models.CASCADE, related_name="activities")
    title = models.CharField(max_length=200)
    activity_type = models.CharField(max_length=12, choices=ACTIVITY_TYPE_CHOICES, default="event")
    description = models.TextField(blank=True)
    outcome = models.CharField(max_length=200, blank=True, help_text="Award / result / achievement")
    date = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-created_at"]

    def __str__(self):
        return f"{self.club.name} · {self.title}"


class ClubBudget(models.Model):
    CATEGORY_CHOICES = [("allocation", "Allocation"), ("expense", "Expense")]

    club = models.ForeignKey(Club, on_delete=models.CASCADE, related_name="budget")
    category = models.CharField(max_length=12, choices=CATEGORY_CHOICES)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    description = models.CharField(max_length=200)
    date = models.DateField(default=timezone.localdate)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date"]

    def __str__(self):
        return f"{self.club.name} · {self.get_category_display()} · {self.amount}"


# =========================================================
# SCHOOL EVENTS CALENDAR
# =========================================================
class CoCurricularEvent(OrganisationScoped):
    CATEGORY_CHOICES = [("sports", "Sports"), ("clubs", "Clubs"), ("academic", "Academic"),
                        ("cultural", "Cultural"), ("administrative", "Administrative"),
                        ("holiday", "Holiday")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, null=True,
                               blank=True, related_name="sports_events")
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES, default="sports")
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)
    venue = models.CharField(max_length=120, blank=True)
    team = models.ForeignKey(SportTeam, on_delete=models.SET_NULL, null=True, blank=True, related_name="events")
    club = models.ForeignKey(Club, on_delete=models.SET_NULL, null=True, blank=True, related_name="events")
    rsvp_enabled = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["start_date"]

    def __str__(self):
        return self.title

    @property
    def rsvp_count(self):
        return self.rsvps.filter(attending=True).count()


class EventRSVP(models.Model):
    event = models.ForeignKey(CoCurricularEvent, on_delete=models.CASCADE, related_name="rsvps")
    student = models.ForeignKey("results.Student", on_delete=models.CASCADE, related_name="event_rsvps")
    attending = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["event", "student"], name="unique_event_rsvp")]

    def __str__(self):
        return f"{self.student.name} · {self.event.title}"


class EventPhoto(models.Model):
    event = models.ForeignKey(CoCurricularEvent, on_delete=models.CASCADE, related_name="photos")
    image = models.ImageField(upload_to="sports/events/")
    caption = models.CharField(max_length=200, blank=True)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Photo for {self.event.title}"


# =========================================================
# TOURNAMENTS & COMPETITIONS
# =========================================================
class Tournament(OrganisationScoped):
    FORMAT_CHOICES = [
        ("knockout", "Knockout"),
        ("league", "Single round robin"),
        ("league_double", "Double round robin"),
        ("groups_knockout", "Groups then knockout"),
        ("groups", "Groups only"),
    ]
    STATUS_CHOICES = [("draft", "Draft"), ("active", "Active"), ("completed", "Completed")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, null=True,
                               blank=True, related_name="sports_tournaments")
    name = models.CharField(max_length=160)
    sport = models.CharField(max_length=20, choices=SPORT_CHOICES)
    format = models.CharField(max_length=20, choices=FORMAT_CHOICES, default="knockout")
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default="draft")
    teams = models.ManyToManyField(SportTeam, related_name="tournaments", blank=True)
    #: Competition squad rules. Blank = the standard football defaults.
    squad_size = models.PositiveSmallIntegerField(
        null=True, blank=True, help_text="Players named in a squad (default 18).")
    substitutes_limit = models.PositiveSmallIntegerField(
        null=True, blank=True, help_text="Substitutes named on the bench (default 7).")
    substitutions_allowed = models.PositiveSmallIntegerField(
        null=True, blank=True, help_text="Substitutions permitted during the match (default 5).")
    approval_required = models.BooleanField(
        default=False, help_text="Squads must be reviewed and approved before matchday.")

    # -- competition configuration -------------------------------------
    season = models.CharField(max_length=20, blank=True, db_index=True)
    age_group = models.CharField(max_length=10, choices=AGE_GROUP_CHOICES, default="open")
    gender = models.CharField(max_length=10, choices=GENDER_CHOICES, default="mixed")
    points_win = models.PositiveSmallIntegerField(default=3)
    points_draw = models.PositiveSmallIntegerField(default=1)
    points_loss = models.PositiveSmallIntegerField(default=0)
    group_count = models.PositiveSmallIntegerField(default=2)
    qualify_per_group = models.PositiveSmallIntegerField(default=2)
    venue = models.CharField(max_length=120, blank=True)
    description = models.TextField(blank=True)
    #: Registry version captured at creation — historical rules stay readable.
    ruleset_version = models.CharField(max_length=12, default="1.0")
    published = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.name

    @property
    def champion(self):
        if self.format == "knockout":
            finals = self.tournament_matches.select_related("match__team").filter(round__gt=0).order_by("-round")
            final = finals.first()
            if final and final.match is not None and final.match.status == "completed" and final.match.home_score is not None:
                return final.match.team if final.match.home_score > (final.match.away_score or 0) else None
            return None
        # League: top of standings
        standings = sorted(self.teams.all(), key=lambda t: (t.points, t.goals_for - t.goals_against), reverse=True)
        return standings[0] if standings else None

    @property
    def champion_label(self):
        """Champion's name, including a visiting school's side (for display)."""
        if self.format == "knockout":
            final = self.tournament_matches.select_related("match__team").order_by(
                "-round", "position").first()
            if final is None:
                return ""
            if final.match_id:
                if final.match.status == "completed" and final.match.home_score is not None:
                    if final.match.home_score > (final.match.away_score or 0):
                        return final.home_name
                    if final.match.home_score < (final.match.away_score or 0):
                        return final.away_name
                    return ""
                return ""
            if final.winner_label:
                return final.winner_label
            if final.home_score is not None and final.away_score is not None:
                if final.home_score > final.away_score:
                    return final.home_name
                if final.away_score > final.home_score:
                    return final.away_name
            return ""
        standings_rows = sorted(
            self.teams.all(), key=lambda t: (t.points, t.goals_for - t.goals_against), reverse=True)
        return standings_rows[0].name if standings_rows else ""


class TournamentEntry(models.Model):
    """A tournament participant.

    Either one of our own teams (``team`` set) or a visiting school's side
    (``team`` empty, ``school_name`` filled). Keeping both in one table lets
    inter-school invitations use the same bracket, fixtures and honours board
    without ever exposing another school's records.
    """

    tournament = models.ForeignKey(Tournament, on_delete=models.CASCADE, related_name="entries")
    team = models.ForeignKey(SportTeam, on_delete=models.SET_NULL, null=True, blank=True,
                             related_name="tournament_entries")
    name = models.CharField(max_length=120, help_text="Team name as it appears on the draw")
    school_name = models.CharField(max_length=160, blank=True)
    contact_name = models.CharField(max_length=120, blank=True)
    contact_phone = models.CharField(max_length=40, blank=True)
    seed = models.PositiveSmallIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["seed", "name"]
        constraints = [
            models.UniqueConstraint(fields=["tournament", "name"], name="unique_tournament_entry_name"),
        ]

    def __str__(self):
        return f"{self.name} ({self.school_name})" if self.school_name else self.name

    @property
    def is_external(self):
        return self.team_id is None

    @property
    def school_label(self):
        if self.school_name:
            return self.school_name
        return self.team.school.name if self.team_id and self.team.school_id else ""


class TournamentMatch(models.Model):
    tournament = models.ForeignKey(Tournament, on_delete=models.CASCADE, related_name="tournament_matches")
    match = models.ForeignKey(Match, on_delete=models.CASCADE, null=True, blank=True,
                              related_name="tournament_matches")
    round = models.PositiveSmallIntegerField(default=1)
    position = models.PositiveSmallIntegerField(default=0)
    bracket_label = models.CharField(max_length=20, blank=True)
    #: Names captured at draw time, so a tie still displays when neither side
    #: is one of our teams (visiting schools) and when a team is later removed.
    home_label = models.CharField(max_length=120, blank=True)
    away_label = models.CharField(max_length=120, blank=True)
    #: Scores for ties between two visiting sides (no Match row to attach to).
    home_score = models.PositiveSmallIntegerField(null=True, blank=True)
    away_score = models.PositiveSmallIntegerField(null=True, blank=True)
    winner_label = models.CharField(max_length=120, blank=True)

    # -- draw, scheduling and result approval ---------------------------
    STAGE_CHOICES = [("group", "Group stage"), ("league", "League"),
                     ("knockout", "Knockout")]
    RESULT_STATES = [("scheduled", "Scheduled"), ("submitted", "Awaiting approval"),
                     ("approved", "Approved"), ("disputed", "Disputed")]

    home_entry = models.ForeignKey(
        TournamentEntry, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="home_ties")
    away_entry = models.ForeignKey(
        TournamentEntry, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="away_ties")
    stage = models.CharField(max_length=10, choices=STAGE_CHOICES, default="knockout")
    group_name = models.CharField(max_length=40, blank=True)
    kickoff = models.DateTimeField(null=True, blank=True)
    venue = models.CharField(max_length=120, blank=True)
    status = models.CharField(max_length=12, choices=RESULT_STATES, default="scheduled",
                              db_index=True)
    submitted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                     null=True, blank=True, related_name="+")
    submitted_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                    null=True, blank=True, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)
    notes = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["round", "position"]

    def __str__(self):
        return f"{self.tournament.name} R{self.round} #{self.position}"

    @property
    def home_name(self):
        return self.home_label or (self.match.team.name if self.match_id else "TBC")

    @property
    def away_name(self):
        return self.away_label or (self.match.opponent if self.match_id else "TBC")

    @property
    def display_home_score(self):
        if self.match_id:
            return self.match.home_score
        return self.home_score

    @property
    def display_away_score(self):
        if self.match_id:
            return self.match.away_score
        return self.away_score

    @property
    def display_status(self):
        if self.match_id:
            return self.match.get_status_display()
        if self.home_score is not None and self.away_score is not None:
            return "Completed"
        return "Scheduled"


class TournamentAchievement(models.Model):
    PLACEMENT_CHOICES = [("champion", "Champion"), ("runner_up", "Runner-up"), ("third", "3rd place"),
                         ("best_player", "Best player"), ("other", "Other")]

    tournament = models.ForeignKey(Tournament, on_delete=models.CASCADE, related_name="achievements")
    team = models.ForeignKey(SportTeam, on_delete=models.SET_NULL, null=True, blank=True, related_name="achievements")
    student = models.ForeignKey("results.Student", on_delete=models.SET_NULL, null=True, blank=True,
                                related_name="achievements")
    placement = models.CharField(max_length=12, choices=PLACEMENT_CHOICES)
    award = models.CharField(max_length=160, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        who = self.student.name if self.student else (self.team.name if self.team else "—")
        return f"{self.tournament.name} · {who} · {self.get_placement_display()}"


CERTIFICATE_PREFIX = "EDH-SPT"


def next_certificate_serial(year=None):
    """Allocate the next human-readable certificate serial.

    Format: ``EDH-SPT-2026-000001``. Serials are compared as zero-padded
    strings so ``order_by("-serial")`` yields the highest sequence number;
    the unique constraint is the real guarantee, and callers retry on a
    collision (see :meth:`Certificate.save`).
    """
    year = year or timezone.localdate().year
    prefix = f"{CERTIFICATE_PREFIX}-{year}-"
    last = (
        Certificate.objects.filter(serial__startswith=prefix)
        .order_by("-serial")
        .values_list("serial", flat=True)
        .first()
    )
    seq = 1
    if last:
        tail = last.rsplit("-", 1)[-1]
        if tail.isdigit():
            seq = int(tail) + 1
    return f"{prefix}{seq:06d}"


class Certificate(OrganisationScoped):
    CERT_TYPE_CHOICES = [
        ("participation", "Certificate of Participation"),
        ("achievement", "Certificate of Achievement"),
        ("excellence", "Certificate of Excellence"),
        ("champion", "Tournament Champion"),
        ("runner_up", "Tournament Runner-Up"),
        ("leadership", "Leadership Award"),
        ("mvp", "Most Valuable Player"),
        ("contribution", "Outstanding Contribution"),
        # Legacy value kept so older certificates still render correctly.
        ("award", "Award"),
    ]
    CATEGORY_CHOICES = [("sports", "Sports"), ("clubs", "Clubs & Societies")]
    TEMPLATE_CHOICES = [
        ("institutional", "Academic & Institutional"),
        ("excellence", "Sports Excellence"),
    ]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="sports_certificates")
    student = models.ForeignKey("results.Student", on_delete=models.CASCADE, related_name="sports_certificates")
    serial = models.CharField(max_length=32, unique=True, blank=True, db_index=True,
                              help_text="System-generated, never reused (EDH-SPT-YYYY-NNNNNN)")
    certificate_type = models.CharField(max_length=32, choices=CERT_TYPE_CHOICES)
    category = models.CharField(max_length=10, choices=CATEGORY_CHOICES, default="sports")
    title = models.CharField(max_length=200, help_text="Event / tournament / activity name")
    detail = models.CharField(max_length=200, blank=True, help_text="Achievement, placement or award")
    citation = models.TextField(blank=True, help_text="Optional citation shown on the certificate")
    signatory = models.CharField(max_length=120, blank=True, help_text="Authorised signatory")
    template = models.CharField(max_length=16, choices=TEMPLATE_CHOICES, default="institutional")
    date = models.DateField(default=timezone.localdate)
    issued_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    # Revocation keeps the serial traceable: a revoked certificate still
    # exists in the register and verifies as revoked instead of disappearing.
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="revoked_sports_certificates",
    )
    revoke_reason = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        ordering = ["-date", "-id"]

    @property
    def is_revoked(self):
        return self.revoked_at is not None

    def __str__(self):
        return f"{self.student.name} · {self.title}"

    def save(self, *args, **kwargs):
        """Assign a unique serial on first save (retrying on collisions)."""
        if self.serial:
            return super().save(*args, **kwargs)
        from django.db import IntegrityError, transaction

        for _ in range(20):
            self.serial = next_certificate_serial(self.date.year if self.date else None)
            try:
                with transaction.atomic():
                    return super().save(*args, **kwargs)
            except IntegrityError:
                # Another certificate took this serial between allocation and
                # insert — take the next one. Any other integrity failure is a
                # real error and is re-raised untouched.
                taken = Certificate.objects.filter(serial=self.serial).exists()
                self.serial = ""
                if not taken:
                    raise
        raise IntegrityError("Could not allocate a unique certificate serial.")

    @property
    def verify_path_serial(self):
        return self.serial or ""

    #: Headline words used by the printable designs.
    HEADING_WORDS = {
        "participation": "PARTICIPATION",
        "achievement": "ACHIEVEMENT",
        "excellence": "EXCELLENCE",
        "champion": "CHAMPION",
        "runner_up": "RUNNER-UP",
        "leadership": "LEADERSHIP",
        "mvp": "MOST VALUABLE PLAYER",
        "contribution": "OUTSTANDING CONTRIBUTION",
        "award": "ACHIEVEMENT",
    }

    @property
    def heading_top(self):
        return "SPORTS" if self.category == "sports" else "CLUBS & SOCIETIES"

    @property
    def heading_main(self):
        return self.HEADING_WORDS.get(self.certificate_type, "ACHIEVEMENT")

    @property
    def is_participation(self):
        return self.certificate_type == "participation"


# =========================================================
# RESOURCES & EQUIPMENT
# =========================================================
class EquipmentItem(OrganisationScoped):
    CATEGORY_CHOICES = [("ball", "Balls"), ("jersey", "Jerseys"), ("cones", "Cones"),
                        ("equipment", "Equipment"), ("other", "Other")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, null=True,
                               blank=True, related_name="sports_equipment")
    name = models.CharField(max_length=120)
    category = models.CharField(max_length=12, choices=CATEGORY_CHOICES, default="equipment")
    quantity = models.PositiveIntegerField(default=1)
    condition = models.CharField(max_length=10, choices=[("good", "Good"), ("fair", "Fair"), ("poor", "Poor")],
                                 default="good")
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["category", "name"]

    def __str__(self):
        return self.name

    @property
    def out_count(self):
        return self.checkouts.filter(status="out").aggregate(total=models.Sum("quantity"))["total"] or 0

    @property
    def available_count(self):
        """Units currently in the store (never negative)."""
        return max(self.quantity - self.out_count, 0)


class EquipmentCheckout(models.Model):
    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="equipment_checkouts")
    item = models.ForeignKey(EquipmentItem, on_delete=models.CASCADE, related_name="checkouts")
    student = models.ForeignKey("results.Student", on_delete=models.SET_NULL, null=True, blank=True,
                                related_name="equipment_checkouts")
    borrower_name = models.CharField(max_length=120, blank=True)
    quantity = models.PositiveIntegerField(default=1)
    checked_out_at = models.DateTimeField(auto_now_add=True)
    due_return = models.DateField(null=True, blank=True)
    returned_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=[("out", "Out"), ("returned", "Returned")], default="out")

    class Meta:
        ordering = ["-checked_out_at"]

    def __str__(self):
        who = self.student.name if self.student else self.borrower_name
        return f"{self.item.name} → {who}"


class Facility(OrganisationScoped):
    FACILITY_TYPE_CHOICES = [("field", "Sports field"), ("court", "Court"), ("hall", "Hall"),
                             ("pool", "Swimming pool"), ("other", "Other")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, null=True,
                               blank=True, related_name="sports_facilities")
    name = models.CharField(max_length=120)
    facility_type = models.CharField(max_length=12, choices=FACILITY_TYPE_CHOICES, default="field")
    capacity = models.PositiveIntegerField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=[("available", "Available"), ("maintenance", "Maintenance")],
                              default="available")
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class FacilityBooking(models.Model):
    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="facility_bookings")
    facility = models.ForeignKey(Facility, on_delete=models.CASCADE, related_name="bookings")
    booked_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    date = models.DateField()
    start_time = models.TimeField(null=True, blank=True)
    end_time = models.TimeField(null=True, blank=True)
    purpose = models.CharField(max_length=200)
    status = models.CharField(max_length=12, choices=[("approved", "Approved"), ("pending", "Pending"),
                                                      ("declined", "Declined")], default="approved")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["date", "start_time"]

    def __str__(self):
        return f"{self.facility.name} · {self.date} · {self.purpose}"


# =========================================================
# SCOUTING & TALENT IDENTIFICATION
# =========================================================
class ScoutReport(models.Model):
    POTENTIAL_CHOICES = [("high", "High"), ("medium", "Medium"), ("low", "Low")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="scout_reports")
    student = models.ForeignKey("results.Student", on_delete=models.CASCADE, related_name="scout_reports")
    sport = models.CharField(max_length=20, choices=SPORT_CHOICES)
    skills = models.TextField(blank=True)
    strengths = models.TextField(blank=True)
    potential = models.CharField(max_length=10, choices=POTENTIAL_CHOICES, default="medium")
    coach_comments = models.TextField(blank=True)
    consent_given = models.BooleanField(default=False, help_text="Consent to share with external scouts")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.student.name} · {self.get_sport_display()}"


class ParentFeedback(models.Model):
    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="sports_feedback")
    student = models.ForeignKey("results.Student", on_delete=models.CASCADE, related_name="parent_feedback")
    sender_name = models.CharField(max_length=120)
    message = models.TextField()
    is_encouraging = models.BooleanField(default=True)
    read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Feedback for {self.student.name} from {self.sender_name}"


# =========================================================
# PRO EXTENSIONS — independent athletes, officials, training,
# welfare, finance, transport and live scoring
# =========================================================
class Athlete(OrganisationScoped):
    """An athlete profile owned by the organisation, not a school record.

    Clubs, academies and federations register people here directly; a
    school-linked athlete may also point at the learner in ``student`` so
    the school record stays the single source for academic data.
    """

    STATUSES = [
        ("active", "Active"), ("trial", "On trial"),
        ("inactive", "Inactive"), ("transferred", "Transferred"),
    ]
    GENDERS = [("male", "Male"), ("female", "Female"), ("other", "Other")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, null=True,
                               blank=True, related_name="sports_athletes")
    student = models.ForeignKey("results.Student", on_delete=models.SET_NULL, null=True,
                                blank=True, related_name="sports_athlete_profiles")
    first_name = models.CharField(max_length=80)
    last_name = models.CharField(max_length=80)
    date_of_birth = models.DateField(null=True, blank=True)
    gender = models.CharField(max_length=10, choices=GENDERS, blank=True)
    sport = models.CharField(max_length=20, choices=SPORT_CHOICES, default="football")
    position = models.CharField(max_length=60, blank=True)
    membership_number = models.CharField(max_length=40, blank=True, db_index=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=40, blank=True)
    national_id = models.CharField(max_length=40, blank=True)
    guardian_name = models.CharField(max_length=120, blank=True)
    guardian_phone = models.CharField(max_length=40, blank=True)
    status = models.CharField(max_length=12, choices=STATUSES, default="active",
                              db_index=True)
    joined_on = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["first_name", "last_name"]
        indexes = [models.Index(fields=["organisation", "sport", "status"],
                                name="sports_athlete_org_idx")]

    def __str__(self):
        return self.full_name

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}".strip()

    @property
    def age(self):
        if not self.date_of_birth:
            return None
        today = timezone.localdate()
        return today.year - self.date_of_birth.year - (
            (today.month, today.day) < (self.date_of_birth.month, self.date_of_birth.day)
        )

    @property
    def is_minor(self):
        age = self.age
        return age is not None and age < 18


class AthleteTransfer(models.Model):
    """A registration move in or out of the organisation (audit trail)."""

    DIRECTIONS = [("in", "Registered in"), ("out", "Moved out")]
    athlete = models.ForeignKey(Athlete, on_delete=models.CASCADE,
                               related_name="transfers")
    direction = models.CharField(max_length=4, choices=DIRECTIONS, default="in")
    counterpart = models.CharField(max_length=160, blank=True)
    effective_on = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=16, default="completed")
    notes = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class Official(OrganisationScoped):
    """A referee, umpire, scorer or other match official."""

    GRADES = [("local", "Local"), ("regional", "Regional"),
              ("national", "National"), ("international", "International")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, null=True,
                               blank=True, related_name="sports_officials")
    name = models.CharField(max_length=140)
    sport = models.CharField(max_length=20, choices=SPORT_CHOICES, default="football")
    grade = models.CharField(max_length=16, choices=GRADES, default="local")
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=40, blank=True)
    license_number = models.CharField(max_length=40, blank=True)
    is_active = models.BooleanField(default=True)
    notes = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        indexes = [models.Index(fields=["organisation", "sport"],
                                name="sports_official_org_idx")]

    def __str__(self):
        return f"{self.name} ({self.get_sport_display()})"


class MatchAppointment(models.Model):
    """An official appointed to one tie, with confirmation and match fee."""

    ROLES = [("referee", "Referee"), ("assistant", "Assistant referee"),
             ("fourth", "Fourth official"), ("scorer", "Scorer"),
             ("timekeeper", "Timekeeper"), ("delegate", "Match delegate")]
    STATUSES = [("appointed", "Appointed"), ("confirmed", "Confirmed"),
                ("declined", "Declined"), ("completed", "Completed")]

    tournament_match = models.ForeignKey(TournamentMatch, on_delete=models.CASCADE,
                                         related_name="appointments")
    official = models.ForeignKey(Official, on_delete=models.CASCADE,
                                related_name="appointments")
    role = models.CharField(max_length=16, choices=ROLES, default="referee")
    status = models.CharField(max_length=12, choices=STATUSES, default="appointed")
    fee = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    notes = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["role", "official__name"]
        constraints = [models.UniqueConstraint(
            fields=["tournament_match", "official", "role"],
            name="unique_appointment_per_role",
        )]

    def __str__(self):
        return f"{self.official.name} · {self.get_role_display()}"


class TrainingSession(OrganisationScoped):
    """A squad session with a planned load; attendance feeds the load report."""

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, null=True,
                               blank=True, related_name="sports_training_sessions")
    team = models.ForeignKey(SportTeam, on_delete=models.CASCADE, null=True, blank=True,
                             related_name="training_sessions")
    date = models.DateField(default=timezone.localdate)
    start_time = models.TimeField(null=True, blank=True)
    duration_minutes = models.PositiveSmallIntegerField(default=60)
    focus = models.CharField(max_length=120, blank=True)
    intensity = models.PositiveSmallIntegerField(
        default=5, validators=[MinValueValidator(1), MaxValueValidator(10)])
    venue = models.CharField(max_length=120, blank=True)
    notes = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]
        indexes = [models.Index(fields=["organisation", "date"],
                                name="sports_training_org_idx")]

    def __str__(self):
        return f"{self.team.name if self.team_id else 'Session'} · {self.date}"

    @property
    def planned_load(self):
        return self.duration_minutes * self.intensity

    @property
    def attendance_rate(self):
        rows = list(self.attendance.all())
        if not rows:
            return None
        return round(sum(1 for row in rows if row.present) / len(rows) * 100)


class TrainingAttendance(models.Model):
    session = models.ForeignKey(TrainingSession, on_delete=models.CASCADE,
                                related_name="attendance")
    athlete = models.ForeignKey(Athlete, on_delete=models.CASCADE,
                                related_name="training_attendance")
    present = models.BooleanField(default=True)
    rpe = models.PositiveSmallIntegerField(null=True, blank=True)
    note = models.CharField(max_length=160, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=["session", "athlete"], name="unique_attendance_per_session")]

    def __str__(self):
        return f"{self.athlete.full_name} · {'present' if self.present else 'absent'}"


class WelfareRecord(OrganisationScoped):
    """Injury, illness, wellbeing and consent records for one athlete."""

    KINDS = [("injury", "Injury"), ("illness", "Illness"),
             ("wellbeing", "Wellbeing check-in"), ("consent", "Guardian consent")]
    STATUSES = [("open", "Open"), ("recovering", "Recovering"),
                ("closed", "Closed")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, null=True,
                               blank=True, related_name="sports_welfare_records")
    athlete = models.ForeignKey(Athlete, on_delete=models.CASCADE,
                                related_name="welfare_records")
    kind = models.CharField(max_length=12, choices=KINDS, default="injury")
    title = models.CharField(max_length=160)
    occurred_on = models.DateField(default=timezone.localdate)
    status = models.CharField(max_length=12, choices=STATUSES, default="open",
                              db_index=True)
    return_on = models.DateField(null=True, blank=True)
    restricted_notes = models.TextField(
        blank=True, help_text="Clinical detail — visible to welfare staff only.")
    guardian_consent = models.BooleanField(default=False)
    clearance_required = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-occurred_on", "-id"]
        indexes = [models.Index(fields=["organisation", "status"],
                                name="sports_welfare_org_idx")]

    def __str__(self):
        return f"{self.athlete.full_name} · {self.title}"


class SportsTransaction(OrganisationScoped):
    """Sports income or expense, including M-Pesa reconciliation state."""

    DIRECTIONS = [("income", "Income"), ("expense", "Expense")]
    CATEGORIES = [
        ("fees", "Player fees"), ("entry", "Competition entry"),
        ("gate", "Gate and tickets"), ("sponsorship", "Sponsorship"),
        ("kit", "Kit and equipment"), ("transport", "Transport"),
        ("medical", "Medical"), ("officials", "Officials"),
        ("facility", "Facility hire"), ("other", "Other"),
    ]
    METHODS = [("mpesa", "M-Pesa"), ("cash", "Cash"), ("bank", "Bank"),
               ("card", "Card")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, null=True,
                               blank=True, related_name="sports_transactions")
    direction = models.CharField(max_length=8, choices=DIRECTIONS, default="income")
    category = models.CharField(max_length=16, choices=CATEGORIES, default="other")
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    method = models.CharField(max_length=8, choices=METHODS, default="mpesa")
    reference = models.CharField(max_length=80, blank=True, db_index=True)
    occurred_on = models.DateField(default=timezone.localdate)
    description = models.CharField(max_length=200, blank=True)
    team = models.ForeignKey(SportTeam, on_delete=models.SET_NULL, null=True, blank=True,
                             related_name="transactions")
    tournament = models.ForeignKey(Tournament, on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name="transactions")
    reconciled = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-occurred_on", "-id"]
        indexes = [models.Index(fields=["organisation", "occurred_on"],
                                name="sports_txn_org_idx")]

    def __str__(self):
        return f"{self.get_direction_display()} {self.amount} · {self.get_category_display()}"

    @property
    def signed_amount(self):
        return self.amount if self.direction == "income" else -self.amount


class MpesaMessage(OrganisationScoped):
    """An M-Pesa confirmation line awaiting or holding a reconciliation match."""

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, null=True,
                               blank=True, related_name="sports_mpesa_messages")
    code = models.CharField(max_length=40)
    phone = models.CharField(max_length=40, blank=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    received_at = models.DateTimeField(default=timezone.now)
    raw_text = models.TextField(blank=True)
    transaction = models.OneToOneField(SportsTransaction, on_delete=models.SET_NULL,
                                       null=True, blank=True,
                                       related_name="mpesa_message")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-received_at"]
        constraints = [models.UniqueConstraint(
            fields=["organisation", "code"], name="unique_mpesa_code_per_org")]

    def __str__(self):
        return f"{self.code} · {self.amount}"


class TransportTrip(OrganisationScoped):
    """A team trip: where, when, who drives and what it costs."""

    STATUSES = [("planned", "Planned"), ("confirmed", "Confirmed"),
                ("completed", "Completed"), ("cancelled", "Cancelled")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, null=True,
                               blank=True, related_name="sports_trips")
    team = models.ForeignKey(SportTeam, on_delete=models.SET_NULL, null=True, blank=True,
                             related_name="trips")
    tournament = models.ForeignKey(Tournament, on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name="trips")
    departure_at = models.DateTimeField()
    return_at = models.DateTimeField(null=True, blank=True)
    origin = models.CharField(max_length=120, blank=True)
    destination = models.CharField(max_length=160)
    vehicle = models.CharField(max_length=80, blank=True)
    driver_name = models.CharField(max_length=120, blank=True)
    driver_phone = models.CharField(max_length=40, blank=True)
    seats = models.PositiveSmallIntegerField(default=0)
    cost = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    status = models.CharField(max_length=12, choices=STATUSES, default="planned")
    notes = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["departure_at"]
        indexes = [models.Index(fields=["organisation", "departure_at"],
                                name="sports_trip_org_idx")]

    def __str__(self):
        return f"{self.destination} · {self.departure_at:%d %b %H:%M}"


class LiveMatch(OrganisationScoped):
    """A live scoreboard driven by the sport's scoring model.

    ``state`` is the authoritative scoreboard document; ``home_score`` /
    ``away_score`` / ``home_sets`` / ``away_sets`` are denormalised for lists
    and filters. Every change is an append-only :class:`ScoreEvent`, which is
    what makes offline replay idempotent: the client sends a unique
    ``client_event_id`` and a repeated delivery changes nothing.
    """

    STATUSES = [("scheduled", "Scheduled"), ("live", "Live"),
                ("paused", "Paused"), ("finished", "Finished")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, null=True,
                               blank=True, related_name="sports_live_matches")
    tournament_match = models.ForeignKey(TournamentMatch, on_delete=models.SET_NULL,
                                         null=True, blank=True, related_name="live_matches")
    match = models.ForeignKey(Match, on_delete=models.SET_NULL, null=True, blank=True,
                              related_name="live_matches")
    sport = models.CharField(max_length=20, choices=SPORT_CHOICES, default="football")
    scoring = models.CharField(max_length=12, default="goals")
    home_name = models.CharField(max_length=120)
    away_name = models.CharField(max_length=120)
    home_score = models.PositiveIntegerField(default=0)
    away_score = models.PositiveIntegerField(default=0)
    home_sets = models.PositiveSmallIntegerField(default=0)
    away_sets = models.PositiveSmallIntegerField(default=0)
    period = models.PositiveSmallIntegerField(default=1)
    status = models.CharField(max_length=10, choices=STATUSES, default="scheduled",
                              db_index=True)
    state = models.JSONField(default=dict, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["organisation", "status"],
                                name="sports_live_org_idx")]

    def __str__(self):
        return f"{self.home_name} v {self.away_name}"


class ScoreEvent(models.Model):
    """One idempotent scoreboard change (append-only)."""

    KINDS = [("point", "Point"), ("set", "Set won"), ("period", "Period"),
             ("time", "Time / distance"), ("note", "Note"), ("undo", "Undo"),
             ("start", "Start"), ("finish", "Finish")]

    live = models.ForeignKey(LiveMatch, on_delete=models.CASCADE,
                             related_name="events")
    client_event_id = models.CharField(max_length=64)
    kind = models.CharField(max_length=10, choices=KINDS, default="point")
    side = models.CharField(max_length=5, blank=True)  # home / away
    value = models.PositiveSmallIntegerField(default=1)
    period = models.PositiveSmallIntegerField(default=1)
    note = models.CharField(max_length=160, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]
        constraints = [models.UniqueConstraint(
            fields=["live", "client_event_id"], name="unique_live_event_id")]
