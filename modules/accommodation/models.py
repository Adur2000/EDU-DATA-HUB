"""Accommodation module models.

Dormitory -> Room -> Bed hierarchy with bed-type metadata and one active
allocation per bed. Every per-school table carries a school FK for tenant
isolation, matching the conventions of the other modules (transport,
library, sports). Successful allocation flips ``Bed.is_occupied`` inside
the same transaction; vacating frees the bed and stamps ``vacated_date``.
"""
from django.conf import settings
from django.db import models


class Dormitory(models.Model):
    """A boarding house, e.g. "Kilimanjaro Boys"."""

    GENDER_CHOICES = [
        ("Boys", "Boys"),
        ("Girls", "Girls"),
        ("Mixed", "Mixed"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="dormitories"
    )
    name = models.CharField(max_length=100)
    gender = models.CharField(max_length=10, choices=GENDER_CHOICES, default="Mixed")
    warden = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="wardened_dormitories",
    )
    capacity = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["school", "name"], name="uniq_dormitory_name_per_school"
            )
        ]

    def __str__(self):
        return self.name

    @property
    def room_count(self):
        return self.rooms.count()

    @property
    def occupied_beds(self):
        return Bed.objects.filter(room__dormitory=self, is_occupied=True).count()


class Room(models.Model):
    """A room inside a dormitory, e.g. "A-101"."""

    dormitory = models.ForeignKey(
        Dormitory, on_delete=models.CASCADE, related_name="rooms"
    )
    room_number = models.CharField(max_length=30)
    capacity = models.PositiveIntegerField(default=0)
    is_under_maintenance = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["room_number"]
        constraints = [
            models.UniqueConstraint(
                fields=["dormitory", "room_number"],
                name="uniq_room_number_per_dormitory",
            )
        ]

    def __str__(self):
        return f"{self.dormitory.name} · {self.room_number}"


class BedType(models.Model):
    """Bed category, e.g. Single / Bunk / Double."""

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="bed_types"
    )
    name = models.CharField(max_length=50)
    description = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["school", "name"], name="uniq_bedtype_name_per_school"
            )
        ]

    def __str__(self):
        return self.name


class Bed(models.Model):
    """A single bed inside a room."""

    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name="beds")
    bed_number = models.CharField(max_length=30, help_text='e.g. "B1", "B2"')
    bed_type = models.ForeignKey(
        BedType, on_delete=models.PROTECT, related_name="beds"
    )
    is_occupied = models.BooleanField(default=False)
    is_under_maintenance = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["room__dormitory__name", "room__room_number", "bed_number"]
        constraints = [
            models.UniqueConstraint(
                fields=["room", "bed_number"], name="uniq_bed_number_per_room"
            )
        ]

    def __str__(self):
        return f"{self.room} · {self.bed_number}"

    @property
    def status(self):
        if self.is_under_maintenance:
            return "Maintenance"
        return "Occupied" if self.is_occupied else "Vacant"


class BedAllocation(models.Model):
    """A student assigned to a bed. One *live* allocation per bed.

    ``bed`` is a plain FK so a bed keeps its vacated history and can be
    handed to the next student; the partial unique constraint below is what
    enforces "one active allocation per bed" without blocking re-use.
    """

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="bed_allocations"
    )
    bed = models.ForeignKey(
        Bed, on_delete=models.CASCADE, related_name="allocations"
    )
    student = models.ForeignKey(
        "results.Student", on_delete=models.CASCADE, related_name="bed_allocations"
    )
    allocated_date = models.DateTimeField(auto_now_add=True)
    vacated_date = models.DateTimeField(null=True, blank=True)
    allocated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="bed_allocations_made",
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-allocated_date"]
        indexes = [
            models.Index(fields=["school", "is_active"], name="accom_school_active_idx"),
            models.Index(fields=["student", "is_active"], name="accom_student_active_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["bed"],
                condition=models.Q(is_active=True),
                name="uniq_active_allocation_per_bed",
            )
        ]

    def __str__(self):
        return f"{self.student} → {self.bed}"
