"""Promotion & class transition tests: rules, approval gate and history."""

from datetime import date, timedelta

from django.test import TestCase
from django.urls import reverse

from modules.admissions.models import AdmissionApplication
from results.models import (
    AcademicYear,
    Exam,
    Invoice,
    Result,
    School,
    SchoolClass,
    SchoolSubscription,
    Student,
    Stream,
    Subject,
    User,
)

from . import services
from .models import (
    PromotionBatch,
    PromotionPeriod,
    PromotionRecord,
    StudentClassPlacement,
)


class PromotionTestBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Promotion Academy", code="PRM1")
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"plan_type": "paid",
                      "end_date": date.today() + timedelta(days=90)},
        )
        self.user = User.objects.create_user(
            username="promo_admin", email="promo@test.local", password="x",
            role="admin")
        self.user.school = self.school
        self.user.save()
        self.client.force_login(self.user)

        self.from_year = AcademicYear.objects.create(
            school=self.school, name="2026")
        self.to_year = AcademicYear.objects.create(
            school=self.school, name="2027")
        self.grade_one = SchoolClass.objects.create(
            school=self.school, name="Grade 1", promotion_order=1)
        self.grade_two = SchoolClass.objects.create(
            school=self.school, name="Grade 2", promotion_order=2)
        self.stream_blue = Stream.objects.create(school=self.school, name="Blue")
        self.stream_green = Stream.objects.create(school=self.school, name="Green")
        self.grade_three_blue = SchoolClass.objects.create(
            school=self.school, name="Grade 3", stream=self.stream_blue,
            promotion_order=3)
        self.grade_three_green = SchoolClass.objects.create(
            school=self.school, name="Grade 3", stream=self.stream_green,
            promotion_order=3)
        self.other_school = School.objects.create(
            name="Other Promotion Academy", code="PRM2")
        SchoolSubscription.objects.update_or_create(
            school=self.other_school,
            defaults={"plan_type": "paid",
                      "end_date": date.today() + timedelta(days=90)},
        )

    def make_student(self, name, klass=None, student_id=None):
        return Student.objects.create(
            school=self.school,
            student_id=student_id or name[:4].upper().replace(" ", ""),
            name=name,
            student_class=klass,
            enrolment_state="active",
        )

    def make_period(self, **kwargs):
        defaults = dict(
            school=self.school,
            name="End of 2026",
            from_academic_year=self.from_year,
            to_academic_year=self.to_year,
            opens_on=date.today() - timedelta(days=1),
            closes_on=date.today() + timedelta(days=30),
            is_active=True,
            requires_approval=True,
            allow_retention=True,
            max_retention_years=1,
        )
        defaults.update(kwargs)
        return PromotionPeriod.objects.create(**defaults)

    def make_batch(self, period, rows, source_class=None):
        return services.create_batch(
            period, self.user, rows, source_class=source_class,
            notes="test batch")

    def apply(self, batch):
        services.approve_batch(batch, self.user)
        return services.apply_batch(batch, self.user)


class ProgressionTests(PromotionTestBase):
    def test_explicit_class_order_beats_names(self):
        # Deliberately reverse the names to prove the saved order is used.
        self.grade_one.promotion_order = 2
        self.grade_one.save(update_fields=["promotion_order"])
        self.grade_two.promotion_order = 1
        self.grade_two.save(update_fields=["promotion_order"])
        step = services.next_class(self.school, self.grade_two)
        self.assertEqual(step["target"], self.grade_one)

    def test_stream_choice_is_not_guessed(self):
        student = self.make_student("Amina", self.grade_two)
        step = services.next_class(self.school, self.grade_two)
        self.assertTrue(step["requires_placement"])
        self.assertIsNone(step["target"])
        period = self.make_period()
        rows = services.build_preview(period)
        row = next(r for r in rows if r["student"] == student)
        self.assertTrue(row["requires_placement"])

    def test_same_stream_is_followed(self):
        student = self.make_student("Brian", self.grade_two)
        student.student_class = self.grade_three_green
        student.save(update_fields=["student_class"])
        green_two = SchoolClass.objects.create(
            school=self.school, name="Grade 2", stream=self.stream_green,
            promotion_order=2)
        step = services.next_class(self.school, green_two)
        self.assertEqual(step["target"], self.grade_three_green)
        self.assertFalse(step["requires_placement"])

    def test_final_class_is_suggested_for_review_not_graduated(self):
        step = services.next_class(self.school, self.grade_three_blue)
        self.assertTrue(step["final"])
        student = self.make_student("Cynthia", self.grade_three_blue)
        period = self.make_period()
        row = next(r for r in services.build_preview(period)
                   if r["student"] == student)
        self.assertEqual(row["suggested_outcome"], "pending_review")
        self.assertEqual(student.enrolment_state, "active")


class BatchWorkflowTests(PromotionTestBase):
    def test_nothing_moves_until_approved_and_applied(self):
        student = self.make_student("David", self.grade_one)
        period = self.make_period()
        batch = self.make_batch(period, [{
            "student": student, "outcome": "promote",
            "to_class": self.grade_two, "note": "",
        }])
        self.assertEqual(batch.status, "pending_approval")
        student.refresh_from_db()
        self.assertEqual(student.student_class, self.grade_one)

        services.approve_batch(batch, self.user)
        batch.refresh_from_db()
        self.assertEqual(batch.status, "approved")
        student.refresh_from_db()
        self.assertEqual(student.student_class, self.grade_one)

        services.apply_batch(batch, self.user)
        student.refresh_from_db()
        self.assertEqual(student.student_class, self.grade_two)
        self.assertTrue(StudentClassPlacement.objects.filter(
            student=student, school_class=self.grade_two,
            academic_year=self.to_year, is_current=True).exists())
        # The baseline placement was closed, not deleted.
        self.assertTrue(StudentClassPlacement.objects.filter(
            student=student, school_class=self.grade_one,
            is_current=False, ended_on__isnull=False).exists())

    def test_apply_before_approval_is_refused(self):
        student = self.make_student("Eva", self.grade_one)
        period = self.make_period()
        batch = self.make_batch(period, [{
            "student": student, "outcome": "promote",
            "to_class": self.grade_two}])
        with self.assertRaises(services.PromotionError):
            services.apply_batch(batch, self.user)
        student.refresh_from_db()
        self.assertEqual(student.student_class, self.grade_one)

    def test_apply_is_idempotent_for_a_record(self):
        student = self.make_student("Faith", self.grade_one)
        period = self.make_period()
        batch = self.make_batch(period, [{
            "student": student, "outcome": "promote",
            "to_class": self.grade_two}])
        self.apply(batch)
        record = batch.records.get()
        self.assertFalse(services.apply_record(record, self.user))
        self.assertEqual(StudentClassPlacement.objects.filter(
            student=student, is_current=True).count(), 1)

    def test_no_student_record_is_created(self):
        student = self.make_student("George", self.grade_one)
        period = self.make_period()
        before = Student.objects.filter(school=self.school).count()
        batch = self.make_batch(period, [{
            "student": student, "outcome": "promote",
            "to_class": self.grade_two}])
        self.apply(batch)
        self.assertEqual(Student.objects.filter(school=self.school).count(), before)
        self.assertEqual(batch.records.get().student_id, student.pk)

    def test_historical_result_is_never_edited(self):
        student = self.make_student("Hannah", self.grade_one)
        subject = Subject.objects.create(school=self.school, name="Mathematics")
        exam = Exam.objects.create(
            school=self.school, name="Term 1 2026", year=2026)
        result = Result.objects.create(
            student=student, subject=subject, exam=exam, marks=82,
            school=self.school, grading_system=None)
        period = self.make_period()
        batch = self.make_batch(period, [{
            "student": student, "outcome": "promote",
            "to_class": self.grade_two}])
        self.apply(batch)
        result.refresh_from_db()
        student.refresh_from_db()
        self.assertEqual(result.marks, 82)
        self.assertEqual(result.exam.year, 2026)
        self.assertEqual(student.student_class, self.grade_two)

    def test_retention_keeps_class_and_counts_repeats(self):
        student = self.make_student("Irene", self.grade_one)
        period = self.make_period()
        batch = self.make_batch(period, [{
            "student": student, "outcome": "retain", "note": "Needs another year"}])
        self.apply(batch)
        student.refresh_from_db()
        record = batch.records.get()
        record.refresh_from_db()
        self.assertEqual(student.student_class, self.grade_one)
        self.assertEqual(record.repeat_count, 1)
        self.assertTrue(StudentClassPlacement.objects.filter(
            student=student, school_class=self.grade_one,
            academic_year=self.to_year, source="retention").exists())

    def test_retention_disabled_is_refused(self):
        student = self.make_student("Jack", self.grade_one)
        period = self.make_period(allow_retention=False)
        with self.assertRaises(services.PromotionError):
            self.make_batch(period, [{
                "student": student, "outcome": "retain"}])
        self.assertFalse(PromotionRecord.objects.exists())

    def test_graduation_closes_placement_and_sets_state(self):
        student = self.make_student("Kevin", self.grade_three_blue)
        period = self.make_period()
        batch = self.make_batch(period, [{
            "student": student, "outcome": "graduate"}])
        self.apply(batch)
        student.refresh_from_db()
        self.assertEqual(student.enrolment_state, "graduated")
        self.assertFalse(StudentClassPlacement.objects.filter(
            student=student, is_current=True).exists())

    def test_exceptional_placement_needs_a_reason(self):
        student = self.make_student("Lydia", self.grade_one)
        period = self.make_period()
        with self.assertRaises(services.PromotionError):
            self.make_batch(period, [{
                "student": student, "outcome": "exceptional",
                "to_class": self.grade_three_blue, "note": ""}])
        batch = self.make_batch(period, [{
            "student": student, "outcome": "exceptional",
            "to_class": self.grade_three_blue,
            "note": "Skipped a level after assessment"}])
        self.apply(batch)
        student.refresh_from_db()
        self.assertEqual(student.student_class, self.grade_three_blue)

    def test_pending_review_cannot_be_applied(self):
        student = self.make_student("Mary", self.grade_three_blue)
        period = self.make_period()
        batch = self.make_batch(period, [{
            "student": student, "outcome": "pending_review",
            "note": "Awaiting board decision"}])
        services.approve_batch(batch, self.user)
        with self.assertRaises(services.PromotionError):
            services.apply_batch(batch, self.user)
        student.refresh_from_db()
        self.assertEqual(student.student_class, self.grade_three_blue)

    def test_closed_window_blocks_new_batches(self):
        student = self.make_student("Nancy", self.grade_one)
        period = self.make_period(
            opens_on=date.today() - timedelta(days=30),
            closes_on=date.today() - timedelta(days=1))
        with self.assertRaises(services.PromotionError):
            self.make_batch(period, [{
                "student": student, "outcome": "promote",
                "to_class": self.grade_two}])

    def test_cross_school_student_is_refused(self):
        other_student = Student.objects.create(
            school=self.other_school, student_id="OTH1",
            name="Other Learner", student_class=None)
        period = self.make_period()
        with self.assertRaises(services.PromotionError):
            self.make_batch(period, [{
                "student": other_student, "outcome": "promote",
                "to_class": self.grade_two}])


class IntegrationTests(PromotionTestBase):
    def test_arrears_are_flagged_not_hidden(self):
        student = self.make_student("Olive", self.grade_one)
        Invoice.objects.create(
            school=self.school, student=student, term="Term 1",
            invoice_number="INV-1", tuition=1500)
        period = self.make_period(block_on_arrears=True)
        row = next(r for r in services.build_preview(period)
                   if r["student"] == student)
        self.assertGreater(row["balance"], 0)
        self.assertTrue(any("Outstanding" in reason for reason in row["reasons"]))
        self.assertTrue(row["eligible"])

    def test_linked_enrolment_application_is_marked_re_enrolled(self):
        student = self.make_student("Peter", self.grade_one)
        application = AdmissionApplication.objects.create(
            school=self.school, reference="APP-2026-0001",
            full_name="Peter", status="enrolled", source="native",
            student=student, academic_year=self.from_year)
        period = self.make_period()
        batch = self.make_batch(period, [{
            "student": student, "outcome": "promote",
            "to_class": self.grade_two}])
        self.apply(batch)
        application.refresh_from_db()
        self.assertIsNotNone(application.reenrolled_at)
        self.assertEqual(application.academic_year, self.to_year)

    def test_audit_entry_is_written(self):
        from results.models import AuditLog

        student = self.make_student("Quinn", self.grade_one)
        period = self.make_period()
        batch = self.make_batch(period, [{
            "student": student, "outcome": "promote",
            "to_class": self.grade_two}])
        self.apply(batch)
        entry = AuditLog.objects.filter(
            model_name="Student", object_id=str(student.pk),
            action="Promoted to the next class").first()
        self.assertIsNotNone(entry)
        self.assertEqual(entry.after["class"], str(self.grade_two))

    def test_applied_learner_is_hidden_from_the_next_preview(self):
        student = self.make_student("Rita", self.grade_one)
        period = self.make_period()
        batch = self.make_batch(period, [{
            "student": student, "outcome": "promote",
            "to_class": self.grade_two}])
        self.apply(batch)
        rows = services.build_preview(period)
        self.assertFalse(any(row["student"].pk == student.pk for row in rows))


class PromotionViewTests(PromotionTestBase):
    def test_dashboard_and_tools_render(self):
        period = self.make_period()
        student = self.make_student("Sara", self.grade_one)
        for url in (
            reverse("module_promotion:dashboard"),
            reverse("module_promotion:periods"),
            reverse("module_promotion:placements"),
            f"{reverse('module_promotion:batch_new')}?period={period.pk}",
        ):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)

        batch = self.make_batch(period, [{
            "student": student, "outcome": "promote",
            "to_class": self.grade_two}])
        response = self.client.get(
            reverse("module_promotion:batch_detail", args=[batch.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, batch.reference)

    def test_creating_a_batch_through_the_view(self):
        period = self.make_period()
        student = self.make_student("Tina", self.grade_one)
        response = self.client.post(
            reverse("module_promotion:batch_new"),
            {
                "period": period.pk,
                "source_class": self.grade_one.pk,
                "select": [student.pk],
                f"outcome_{student.pk}": "promote",
                f"to_class_{student.pk}": self.grade_two.pk,
                "notes": "From the view",
            },
        )
        self.assertEqual(response.status_code, 302)
        batch = PromotionBatch.objects.get()
        self.assertEqual(batch.records.get().student, student)
        student.refresh_from_db()
        self.assertEqual(student.student_class, self.grade_one)

    def test_other_school_batch_is_not_reachable(self):
        period = self.make_period()
        student = self.make_student("Uma", self.grade_one)
        batch = self.make_batch(period, [{
            "student": student, "outcome": "promote",
            "to_class": self.grade_two}])
        other_user = User.objects.create_user(
            username="other_admin", email="other@test.local", password="x",
            role="admin")
        other_user.school = self.other_school
        other_user.save()
        self.client.force_login(other_user)
        response = self.client.get(
            reverse("module_promotion:batch_detail", args=[batch.pk]))
        self.assertEqual(response.status_code, 404)
