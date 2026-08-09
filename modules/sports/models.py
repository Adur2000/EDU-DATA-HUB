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

SPORT_CHOICES = [
    ("football", "Football"),
    ("basketball", "Basketball"),
    ("rugby", "Rugby"),
    ("athletics", "Athletics"),
    ("volleyball", "Volleyball"),
    ("swimming", "Swimming"),
    ("other", "Other"),
]
AGE_GROUP_CHOICES = [("U14", "U14"), ("U16", "U16"), ("U19", "U19"), ("open", "Open")]
GENDER_CHOICES = [("boys", "Boys"), ("girls", "Girls"), ("mixed", "Mixed")]


# =========================================================
# SPORTS TEAMS
# =========================================================
class SportTeam(models.Model):
    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="sports_teams")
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
        constraints = [
            models.UniqueConstraint(fields=["team", "student"], name="unique_sports_team_member"),
        ]

    def __str__(self):
        return f"{self.student.name} · {self.team.name}"


class Match(models.Model):
    MATCH_TYPE_CHOICES = [("friendly", "Friendly"), ("league", "League"), ("tournament", "Tournament")]
    STATUS_CHOICES = [("scheduled", "Scheduled"), ("live", "Live"), ("completed", "Completed"),
                      ("cancelled", "Cancelled")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="sports_matches")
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

    class Meta:
        ordering = ["member__student__name"]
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
class Club(models.Model):
    CLUB_TYPE_CHOICES = [("academic", "Academic"), ("arts", "Arts"), ("social", "Social")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="sports_clubs")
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
class CoCurricularEvent(models.Model):
    CATEGORY_CHOICES = [("sports", "Sports"), ("clubs", "Clubs"), ("academic", "Academic"),
                        ("cultural", "Cultural"), ("administrative", "Administrative"),
                        ("holiday", "Holiday")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="sports_events")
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
class Tournament(models.Model):
    FORMAT_CHOICES = [("knockout", "Knockout"), ("league", "League")]
    STATUS_CHOICES = [("draft", "Draft"), ("active", "Active"), ("completed", "Completed")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="sports_tournaments")
    name = models.CharField(max_length=160)
    sport = models.CharField(max_length=20, choices=SPORT_CHOICES)
    format = models.CharField(max_length=12, choices=FORMAT_CHOICES, default="knockout")
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default="draft")
    teams = models.ManyToManyField(SportTeam, related_name="tournaments", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.name

    @property
    def champion(self):
        if self.format == "knockout":
            finals = self.tournament_matches.filter(round__gt=0).order_by("-round")
            final = finals.first()
            if final and final.match.status == "completed" and final.match.home_score is not None:
                return final.match.team if final.match.home_score > (final.match.away_score or 0) else None
            return None
        # League: top of standings
        standings = sorted(self.teams.all(), key=lambda t: (t.points, t.goals_for - t.goals_against), reverse=True)
        return standings[0] if standings else None


class TournamentMatch(models.Model):
    tournament = models.ForeignKey(Tournament, on_delete=models.CASCADE, related_name="tournament_matches")
    match = models.ForeignKey(Match, on_delete=models.CASCADE, related_name="tournament_matches")
    round = models.PositiveSmallIntegerField(default=1)
    position = models.PositiveSmallIntegerField(default=0)
    bracket_label = models.CharField(max_length=20, blank=True)

    class Meta:
        ordering = ["round", "position"]

    def __str__(self):
        return f"{self.tournament.name} R{self.round} #{self.position}"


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


class Certificate(models.Model):
    CERT_TYPE_CHOICES = [("participation", "Participation"), ("award", "Award")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="sports_certificates")
    student = models.ForeignKey("results.Student", on_delete=models.CASCADE, related_name="sports_certificates")
    certificate_type = models.CharField(max_length=14, choices=CERT_TYPE_CHOICES)
    title = models.CharField(max_length=200, help_text="Event / tournament / activity name")
    detail = models.CharField(max_length=200, blank=True, help_text="Achievement, placement or award")
    date = models.DateField(default=timezone.localdate)
    issued_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date"]

    def __str__(self):
        return f"{self.student.name} · {self.title}"


# =========================================================
# RESOURCES & EQUIPMENT
# =========================================================
class EquipmentItem(models.Model):
    CATEGORY_CHOICES = [("ball", "Balls"), ("jersey", "Jerseys"), ("cones", "Cones"),
                        ("equipment", "Equipment"), ("other", "Other")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="sports_equipment")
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


class Facility(models.Model):
    FACILITY_TYPE_CHOICES = [("field", "Sports field"), ("court", "Court"), ("hall", "Hall"),
                             ("pool", "Swimming pool"), ("other", "Other")]

    school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name="sports_facilities")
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
