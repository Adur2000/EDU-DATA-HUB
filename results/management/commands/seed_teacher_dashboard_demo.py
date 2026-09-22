"""
Seed demo data for the teacher-portal build (Parts 1-12).

Creates, for a school (default: the demo school or first school):
  • a teacher login (teacher1 / Teach@2026) assigned as class teacher
  • a MarkEntry batch (draft) for marks-entry testing
  • a memo (LearningMaterial) from the admin
  • an approved ResultPublication so portals show report cards
  • teacher attendance rows for the week

Usage:
    python manage.py seed_teacher_dashboard_demo
    python manage.py seed_teacher_dashboard_demo --school DEMO01
"""
from __future__ import annotations

import random
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.utils import timezone

from results.models import (
    School, SchoolClass, Subject, Student, Teacher, Exam, Attendance,
    TeacherAttendance, LearningMaterial, MarkEntry, MarkEntryBatch,
    ResultPublication,
)
from results.grading import calculate_grade


class Command(BaseCommand):
    help = "Seed demo data for teacher dashboard modules"

    def add_arguments(self, parser):
        parser.add_argument("--school", default=None, help="School code (default: first school)")

    def handle(self, *args, **opts):
        User = get_user_model()

        school = None
        if opts["school"]:
            school = School.objects.filter(code__iexact=opts["school"]).first()
        if school is None:
            school = School.objects.first()
        if school is None:
            self.stderr.write("No school found — create one first.")
            return
        self.stdout.write(f"Seeding demo data for: {school.name} ({school.code})")

        # ---- teacher + login ------------------------------------------------
        teacher_user, created = User.objects.get_or_create(
            username="teacher1",
            defaults={"role": "teacher", "school": school,
                      "first_name": "Daniel", "last_name": "Otieno"},
        )
        if created:
            teacher_user.set_password("Teach@2026")
            teacher_user.save()
        teacher = Teacher.objects.filter(user=teacher_user).first()
        if teacher is None:
            teacher = Teacher.objects.create(
                school=school, full_name="Daniel Otieno",
                email="daniel.otieno@demo.ac.ke", user=teacher_user)

        klass = (SchoolClass.objects.filter(school=school, teacher=teacher).first()
                 or SchoolClass.objects.filter(school=school).first())
        if klass is None:
            klass = SchoolClass.objects.create(name="Form 1A", school=school, teacher=teacher)
        if klass.teacher_id != teacher.id:
            klass.teacher = teacher
            klass.save(update_fields=["teacher"])

        subject = (teacher.subjects.first()
                   or Subject.objects.filter(school=school).first())
        if subject is None:
            subject = Subject.objects.create(school=school, name="Mathematics")
        if not teacher.subjects.filter(pk=subject.pk).exists():
            teacher.subjects.add(subject)

        exam = Exam.objects.filter(school=school).order_by("-id").first()
        if exam is None:
            exam = Exam.objects.create(name="Opener Exam", year=timezone.localdate().year,
                                       school=school)

        students = list(Student.objects.filter(school=school, student_class=klass)[:10])
        self.stdout.write(f"Class {klass.name}: {len(students)} students · subject {subject.name}")

        # ---- memo -----------------------------------------------------------
        if not LearningMaterial.objects.filter(school=school, material_type="memo").exists():
            LearningMaterial.objects.create(
                title="Staff Meeting — Friday 4 PM (URGENT)",
                material_type="memo", file="learning_materials/staff_meeting_memo.pdf",
                school=school, uploaded_by=teacher_user)
            self.stdout.write("✓ memo created")

        # ---- marks entry draft batch ---------------------------------------
        if students:
            batch, _ = MarkEntryBatch.objects.get_or_create(
                school_class=klass, exam=exam, subject=subject,
                defaults={"school": school, "teacher": teacher_user, "status": "draft"})
            made = 0
            for s in students:
                _, was_created = MarkEntry.objects.get_or_create(
                    student=s, subject=subject, exam=exam,
                    defaults={"teacher": teacher_user, "school_class": klass,
                              "score": Decimal(random.randint(35, 95)),
                              "grade": "", "status": "draft", "batch": batch})
                if was_created:
                    made += 1
            for m in MarkEntry.objects.filter(batch=batch):
                if m.score is not None and not m.grade:
                    m.grade = calculate_grade(m.score)["grade_code"]
                    m.save(update_fields=["grade"])
            self.stdout.write(f"✓ marks batch ({batch.status}) — {made} new entries")

        # ---- teacher attendance this week ----------------------------------
        today = timezone.localdate()
        for i in range(5):
            d = today - timedelta(days=i)
            existing = TeacherAttendance.objects.filter(teacher=teacher_user, date=d).first()
            if existing is None:
                TeacherAttendance.objects.create(
                    teacher=teacher_user, date=d,
                    login_time=timezone.now() - timedelta(hours=8, minutes=i * 7),
                    status="Present")
        self.stdout.write("✓ teacher attendance (5 days)")

        # ---- some student attendance today ---------------------------------
        if students and not Attendance.objects.filter(date=today, student__in=students).exists():
            for i, s in enumerate(students):
                Attendance.objects.create(
                    student=s, status="Present" if i % 4 else "Absent",
                    updated_by=teacher_user)
            self.stdout.write("✓ student attendance (today)")

        # ---- published results so portals show report cards -----------------
        if klass and not ResultPublication.objects.filter(
                school=school, school_class=klass, status="published").exists():
            ResultPublication.objects.create(
                school=school, school_class=klass, exam=exam,
                term=(getattr(exam.term, "name", "") if exam.term else ""),
                year=exam.year if exam else today.year,
                published_by=teacher_user, status="published")
            self.stdout.write("✓ ResultPublication (published)")

        self.stdout.write(self.style.SUCCESS(
            f"Done. Teacher login → username: teacher1  password: Teach@2026"))
