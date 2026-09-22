from django.conf import settings
from django.db import models


class BoardroomMeeting(models.Model):
    """A board meeting / conference.

    ``school`` is null for Control Tower (CEO) meetings and set for school
    meetings. Every meeting gets a globally-unique ``room_name`` used as the
    La Suite Meet room id for the live audio/video conference.
    """

    STATUS_CHOICES = [
        ("scheduled", "Scheduled"),
        ("live", "Live"),
        ("ended", "Ended"),
        ("cancelled", "Cancelled"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE,
        null=True, blank=True, related_name="boardroom_meetings",
        help_text="Null = Control Tower (CEO) meeting.")
    title = models.CharField(max_length=200)
    agenda = models.TextField(blank=True)
    room_name = models.SlugField(max_length=120, unique=True)
    host = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="hosted_meetings")
    start = models.DateTimeField()
    duration_minutes = models.PositiveIntegerField(default=60)
    video_enabled = models.BooleanField(default=True)
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default="scheduled")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-start"]

    def __str__(self):
        return f"{self.title} ({self.get_status_display()})"

    @property
    def end(self):
        from datetime import timedelta
        return self.start + timedelta(minutes=self.duration_minutes)

    def is_owner(self, user):
        return self.host_id == user.id

    def can_manage(self, user):
        """Host, school admin of the meeting school, or CEO can manage."""
        if user.is_superuser or getattr(user, "role", None) in ("ceo", "super_admin"):
            return True
        if self.school_id and getattr(user, "role", None) == "admin":
            return user.school_id == self.school_id
        return self.host_id == user.id

    def meeting_scope_label(self):
        return self.school.name if self.school else "Control Tower"


class BoardroomAttendee(models.Model):
    ROLE_CHOICES = [
        ("member", "Member"),
        ("chair", "Chair"),
        ("secretary", "Secretary"),
    ]
    STATUS_CHOICES = [
        ("invited", "Invited"),
        ("confirmed", "Confirmed"),
        ("declined", "Declined"),
        ("attended", "Attended"),
    ]

    meeting = models.ForeignKey(
        BoardroomMeeting, on_delete=models.CASCADE, related_name="attendees")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        null=True, blank=True, related_name="meeting_invites")
    name = models.CharField(max_length=150, blank=True)
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default="member")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="invited")
    is_present = models.BooleanField(default=False)
    joined_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["role", "name", "user__username"]

    def __str__(self):
        return self.display_name

    @property
    def display_name(self):
        if self.user_id:
            return (self.user.get_full_name() or self.user.username)
        return self.name or "Guest"


class MinutesItem(models.Model):
    STATUS_CHOICES = [
        ("open", "Open"),
        ("in_progress", "In Progress"),
        ("done", "Done"),
    ]

    meeting = models.ForeignKey(
        BoardroomMeeting, on_delete=models.CASCADE, related_name="minutes_items")
    topic = models.CharField(max_length=200)
    discussion = models.TextField(blank=True)
    decision = models.TextField(blank=True)
    action_owner = models.CharField(max_length=150, blank=True)
    due_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="open")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self):
        return self.topic
