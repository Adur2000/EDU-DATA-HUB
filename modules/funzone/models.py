"""FunZone: private staff recreation and friendly competition per school.

Every match belongs to exactly one school. Players are staff accounts of
that school; the database enforces that by scoping every query through the
caller's ``school`` in the views. Students and parents never reach this app.
"""
from django.conf import settings
from django.db import models


class Match(models.Model):
    GAMES = [
        ("chess", "Morabaraba"),
        ("connect4", "Connect Four"),
        ("quiz", "Staff Quiz Duel"),
        ("word", "Daily Word"),
    ]
    STATUS = [
        ("pending", "Waiting for opponent"),
        ("active", "In play"),
        ("finished", "Finished"),
        ("declined", "Declined"),
        ("cancelled", "Cancelled"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="funzone_matches")
    game = models.CharField(max_length=20, choices=GAMES)
    creator = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="funzone_matches_created")
    opponent = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="funzone_matches_joined", null=True, blank=True)
    status = models.CharField(max_length=12, choices=STATUS, default="pending")
    #: True when the opponent is the FunZone computer, not a colleague.
    vs_computer = models.BooleanField(default=False)
    state = models.JSONField(default=dict, blank=True)
    turn = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        related_name="funzone_turns", null=True, blank=True)
    winner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        related_name="funzone_wins", null=True, blank=True)
    result = models.CharField(max_length=30, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        indexes = [
            models.Index(fields=["school", "game", "status"]),
            models.Index(fields=["school", "creator"]),
            models.Index(fields=["school", "opponent"]),
        ]

    def __str__(self):
        return f"{self.get_game_display()} · {self.school_id} · {self.status}"

    @property
    def players(self):
        return [p for p in (self.creator, self.opponent) if p is not None]

    @property
    def computer_won(self):
        """The computer won: a finished solo game with no user winner.

        A draw keeps ``result = "draw"``, so a draw is never read as a win.
        """
        return bool(
            self.vs_computer
            and self.status == "finished"
            and self.winner_id is None
            and (self.result or "") != "draw"
        )

    @property
    def minutes_per_player(self):
        """The starting Morabaraba clock in minutes, for lists."""
        try:
            seconds = int((self.state or {}).get("clocks", {}).get("w") or 0)
        except (TypeError, ValueError):
            return 0
        return max(1, round(seconds / 60))

    @property
    def result_detail(self):
        """The result text, without the old "computer by " prefix."""
        return (self.result or "").replace("computer by ", "", 1)

    def other_player(self, user):
        if user.pk == self.creator_id:
            return self.opponent
        if self.opponent_id and user.pk == self.opponent_id:
            return self.creator
        return None

    def is_player(self, user):
        return user.pk in {self.creator_id, self.opponent_id}

    def open_for(self, user):
        """True when this user sees the match as a live/pending item."""
        return self.is_player(user) and self.status in ("pending", "active")


class MatchMessage(models.Model):
    """One line of the table talk that belongs to a single match.

    It is a model and not part of ``Match.state`` so two players sending at
    the same time never overwrite each other's move or message.
    """

    match = models.ForeignKey(
        Match, on_delete=models.CASCADE, related_name="messages")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    body = models.CharField(max_length=500)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]
        indexes = [models.Index(fields=["match", "created_at"])]

    def __str__(self):
        return f"{self.match_id} · {self.user_id}: {self.body[:40]}"
