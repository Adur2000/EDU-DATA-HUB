"""Group mock and joint exams: creation, school flow, approval and results."""
from django.test import TestCase
from django.urls import reverse

from . import groups as group_engine
from . import joint_exams
from .models import (
    Exam, GroupExam, MarkEntryBatch, Result, ResultApproval, ResultPublication,
    School, SchoolClass, SchoolGroup, Student, Subject, SubscriptionPlan,
    Teacher, User,
)
from .plans import seed_default_plans


class JointExamTests(TestCase):
    def setUp(self):
        seed_default_plans()
        self.group = SchoolGroup.objects.create(name="Joint Group", group_type="chain")
        self.plan = SubscriptionPlan.objects.get(plan_type="group_starter")
        group_engine.apply_plan_to_group(self.plan, self.group)
        self.school_a = School.objects.create(name="Joint Alpha", code="JA")
        self.school_b = School.objects.create(name="Joint Beta", code="JB")
        self.outsider = School.objects.create(name="Outsider School", code="OUT")
        for school in (self.school_a, self.school_b):
            group_engine.attach_school(self.group, school)
        self.head = User.objects.create_user(
            username="jointhead", password="pass", role="group_admin",
            school_group=self.group,
        )
        self.subject_a = Subject.objects.create(school=self.school_a, name="Mathematics")
        self.subject_b = Subject.objects.create(school=self.school_b, name="Mathematics")
        self.class_a = SchoolClass.objects.create(school=self.school_a, name="Grade 8")
        self.class_b = SchoolClass.objects.create(school=self.school_b, name="Grade 8")
        self.teacher_a = self._teacher(self.school_a, "teach_a", self.class_a, self.subject_a)
        self.teacher_b = self._teacher(self.school_b, "teach_b", self.class_b, self.subject_b)
        self.student_a1 = Student.objects.create(
            school=self.school_a, student_id="JA-1", name="Alpha One",
            student_class=self.class_a,
        )
        self.student_a2 = Student.objects.create(
            school=self.school_a, student_id="JA-2", name="Alpha Two",
            student_class=self.class_a,
        )
        self.student_b1 = Student.objects.create(
            school=self.school_b, student_id="JB-1", name="Beta One",
            student_class=self.class_b,
        )

    def _teacher(self, school, username, klass, subject):
        user = User.objects.create_user(
            username=username, password="pass", role="teacher", school=school,
        )
        teacher = Teacher.objects.create(
            school=school, user=user, full_name=username, email=f"{username}@test.local",
        )
        teacher.subjects.add(subject)
        klass.teacher = teacher
        klass.save(update_fields=["teacher"])
        return user

    def _create(self, campuses=None, subjects=None):
        return joint_exams.create_joint_exam(self.group, self.head, {
            "name": "Group Mock 1",
            "exam_type": "mock",
            "year": "2026",
            "term_name": "Term 1",
            "max_score": "100",
            "campuses": [str(s.pk) for s in (campuses or [self.school_a, self.school_b])],
            "subjects": subjects or ["Mathematics"],
        })

    def _submit(self, teacher, school, klass, exam, subject, scores):
        self.client.force_login(teacher)
        data = {
            "class": str(klass.pk), "exam": str(exam.pk),
            "subject": str(subject.pk), "action": "submit",
        }
        for student, score in scores:
            data[f"score_{student.pk}"] = str(score)
        response = self.client.post(reverse("teacher_marks_entry"), data)
        self.assertEqual(response.status_code, 302)

    def test_head_creates_exam_and_each_campus_gets_a_normal_exam(self):
        self.client.force_login(self.head)
        response = self.client.post(reverse("group_joint_exams"), {
            "name": "Group Mock 1", "exam_type": "mock", "year": "2026",
            "term_name": "Term 1", "max_score": "100",
            "campuses": [str(self.school_a.pk), str(self.school_b.pk)],
            "subjects": ["Mathematics"],
        })
        self.assertEqual(response.status_code, 302)
        exam = GroupExam.objects.get(group=self.group, name="Group Mock 1")
        self.assertEqual(exam.status, "open")
        self.assertEqual(exam.campuses.count(), 2)
        self.assertEqual(exam.subjects.count(), 1)
        linked = Exam.objects.filter(group_exam=exam)
        self.assertEqual(linked.count(), 2)
        self.assertEqual(set(linked.values_list("school_id", flat=True)),
                         {self.school_a.pk, self.school_b.pk})
        self.assertFalse(Exam.objects.filter(group_exam=exam, school=self.outsider).exists())

        # The linked exam is a normal exam for the school's teacher.
        self.client.force_login(self.teacher_a)
        page = self.client.get(reverse("teacher_marks_entry"), {
            "class": self.class_a.pk, "exam": linked.get(school=self.school_a).pk,
            "subject": self.subject_a.pk,
        })
        self.assertEqual(page.status_code, 200)

        self.client.force_login(self.head)
        detail = self.client.get(reverse("group_joint_exam_detail", args=[exam.pk]))
        self.assertEqual(detail.status_code, 200)

    def test_school_entry_group_approval_results_and_exports(self):
        exam = self._create()
        linked_a = exam.campuses.get(school=self.school_a).exam
        linked_b = exam.campuses.get(school=self.school_b).exam

        self._submit(self.teacher_a, self.school_a, self.class_a, linked_a,
                     self.subject_a, [(self.student_a1, 80), (self.student_a2, 40)])
        self._submit(self.teacher_b, self.school_b, self.class_b, linked_b,
                     self.subject_b, [(self.student_b1, 60)])
        self.assertEqual(MarkEntryBatch.objects.filter(exam__group_exam=exam).count(), 2)

        self.client.force_login(self.head)
        detail = self.client.get(reverse("group_joint_exam_detail", args=[exam.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "Approve all pending")
        self.assertEqual(detail.context["monitoring"]["totals"]["pending"], 0)
        self.assertEqual(detail.context["monitoring"]["totals"]["submitted_batches"], 2)

        # Head office approves all pending marks for the schools.
        response = self.client.post(
            reverse("group_joint_exam_action", args=[exam.pk, "approve_all"]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(MarkEntryBatch.objects.filter(
            exam__group_exam=exam, status="submitted").exists())
        self.assertEqual(Result.objects.filter(exam__group_exam=exam).count(), 3)
        self.assertEqual(ResultApproval.objects.filter(
            result__exam__group_exam=exam, status="approved").count(), 3)

        detail = self.client.get(reverse("group_joint_exam_detail", args=[exam.pk]))
        self.assertEqual(detail.context["results"]["learners_count"], 3)
        self.assertEqual(detail.context["results"]["learner_rows"][0]["name"], "Alpha One")
        self.assertEqual(detail.context["results"]["learner_rows"][0]["grade"]["code"], "A")
        self.assertContains(detail, "Alpha One")
        self.assertContains(detail, "Beta One")

        # Joint results and analysis exports.
        for kind in ("results", "analysis"):
            xlsx = self.client.get(reverse(
                "group_joint_exam_export", args=[exam.pk, kind, "xlsx"]))
            self.assertEqual(xlsx.status_code, 200)
            self.assertIn("spreadsheetml", xlsx["Content-Type"])
            pdf = self.client.get(reverse(
                "group_joint_exam_export", args=[exam.pk, kind, "pdf"]))
            self.assertEqual(pdf.status_code, 200)
            self.assertEqual(pdf["Content-Type"], "application/pdf")

        # Publishing freezes the exam and blocks further teacher entry.
        self.client.post(reverse("group_joint_exam_action", args=[exam.pk, "publish"]))
        exam.refresh_from_db()
        self.assertEqual(exam.status, "published")
        self.assertIsNotNone(exam.published_at)
        self.client.force_login(self.teacher_a)
        blocked = self.client.get(reverse("teacher_marks_entry"), {
            "class": self.class_a.pk, "exam": linked_a.pk,
            "subject": self.subject_a.pk,
        })
        self.assertEqual(blocked.status_code, 302)

    def test_head_can_approve_one_campus_only(self):
        exam = self._create()
        linked_a = exam.campuses.get(school=self.school_a).exam
        linked_b = exam.campuses.get(school=self.school_b).exam
        self._submit(self.teacher_a, self.school_a, self.class_a, linked_a,
                     self.subject_a, [(self.student_a1, 70)])
        self._submit(self.teacher_b, self.school_b, self.class_b, linked_b,
                     self.subject_b, [(self.student_b1, 55)])

        self.client.force_login(self.head)
        response = self.client.post(
            reverse("group_joint_exam_action", args=[exam.pk, "approve_campus"]),
            {"campus": self.school_a.pk},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(MarkEntryBatch.objects.get(
            exam=linked_a, status="approved").school_id, self.school_a.pk)
        self.assertEqual(MarkEntryBatch.objects.get(
            exam=linked_b, status="submitted").school_id, self.school_b.pk)

    def test_closed_entry_blocks_teacher_marks(self):
        exam = self._create()
        linked_a = exam.campuses.get(school=self.school_a).exam
        self.client.force_login(self.head)
        self.client.post(reverse("group_joint_exam_action", args=[exam.pk, "close"]))
        self.client.force_login(self.teacher_a)
        response = self.client.get(reverse("teacher_marks_entry"), {
            "class": self.class_a.pk, "exam": linked_a.pk,
            "subject": self.subject_a.pk,
        })
        self.assertEqual(response.status_code, 302)

    def _admin(self, school, username="jointadmin"):
        return User.objects.create_user(
            username=username, password="pass", role="admin", school=school,
        )

    def test_school_admin_publishes_linked_joint_exam_and_group_sees_it(self):
        """School publish sets the linked exam on the publication; monitoring
        reads that publication, and group publish does not disturb it."""
        exam = self._create()
        linked_a = exam.campuses.get(school=self.school_a).exam
        self._submit(self.teacher_a, self.school_a, self.class_a, linked_a,
                     self.subject_a, [(self.student_a1, 80), (self.student_a2, 40)])
        admin = self._admin(self.school_a)
        self.client.force_login(admin)
        batch = MarkEntryBatch.objects.get(exam=linked_a)
        resp = self.client.post(
            reverse("admin_marks_batch_action", args=[batch.pk, "approve"]))
        self.assertEqual(resp.status_code, 302)

        # Publish with no exam chosen: the view must resolve the latest exam
        # and store it on ResultPublication, not NULL.
        resp = self.client.post(reverse("admin_publish_confirm"), {
            "class": self.class_a.id,
        })
        self.assertEqual(resp.status_code, 302)
        pub = ResultPublication.objects.get(school=self.school_a, exam=linked_a)
        self.assertEqual(pub.status, "published")

        monitor = joint_exams.monitoring(exam)
        row_a = next(r for r in monitor["rows"] if r["school"].pk == self.school_a.pk)
        self.assertTrue(row_a["published"])
        self.assertEqual(row_a["status"], "Published")

        # Group publish after school publication keeps the school publication.
        self.client.force_login(self.head)
        self.client.post(reverse("group_joint_exam_action", args=[exam.pk, "publish"]))
        pub.refresh_from_db()
        exam.refresh_from_db()
        self.assertEqual(exam.status, "published")
        self.assertEqual(pub.status, "published")
        monitor = joint_exams.monitoring(exam)
        row_a = next(r for r in monitor["rows"] if r["school"].pk == self.school_a.pk)
        self.assertTrue(row_a["published"])

    def test_group_publish_does_not_block_school_approval_or_publish(self):
        exam = self._create()
        linked_a = exam.campuses.get(school=self.school_a).exam
        self._submit(self.teacher_a, self.school_a, self.class_a, linked_a,
                     self.subject_a, [(self.student_a1, 70), (self.student_a2, 55)])

        # Group publishes first, while the school batch is still submitted.
        self.client.force_login(self.head)
        self.client.post(reverse("group_joint_exam_action", args=[exam.pk, "publish"]))

        admin = self._admin(self.school_a)
        self.client.force_login(admin)
        batch = MarkEntryBatch.objects.get(exam=linked_a)
        resp = self.client.post(
            reverse("admin_marks_batch_action", args=[batch.pk, "approve"]))
        self.assertEqual(resp.status_code, 302)
        batch.refresh_from_db()
        self.assertEqual(batch.status, "approved")

        resp = self.client.post(reverse("admin_publish_confirm"), {
            "class": self.class_a.id, "exam": linked_a.id,
        })
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(ResultPublication.is_published(
            self.school_a, self.class_a, exam=linked_a))
        monitor = joint_exams.monitoring(exam)
        row_a = next(r for r in monitor["rows"] if r["school"].pk == self.school_a.pk)
        self.assertTrue(row_a["published"])

    def test_unpublish_hides_campus_in_group_monitoring(self):
        exam = self._create()
        linked_a = exam.campuses.get(school=self.school_a).exam
        self._submit(self.teacher_a, self.school_a, self.class_a, linked_a,
                     self.subject_a, [(self.student_a1, 65), (self.student_a2, 50)])
        admin = self._admin(self.school_a)
        self.client.force_login(admin)
        batch = MarkEntryBatch.objects.get(exam=linked_a)
        self.client.post(
            reverse("admin_marks_batch_action", args=[batch.pk, "approve"]))
        self.client.post(reverse("admin_publish_confirm"), {
            "class": self.class_a.id, "exam": linked_a.id,
        })
        pub = ResultPublication.objects.get(school=self.school_a, exam=linked_a)
        self.client.post(reverse("admin_unpublish", args=[pub.id]))
        row_a = next(
            r for r in joint_exams.monitoring(exam)["rows"]
            if r["school"].pk == self.school_a.pk
        )
        self.assertFalse(row_a["published"])

    def test_detail_campus_filter_scopes_monitoring_results_and_exports(self):
        from io import BytesIO

        from openpyxl import load_workbook

        exam = self._create()
        linked_a = exam.campuses.get(school=self.school_a).exam
        linked_b = exam.campuses.get(school=self.school_b).exam
        self._submit(self.teacher_a, self.school_a, self.class_a, linked_a,
                     self.subject_a, [(self.student_a1, 80), (self.student_a2, 40)])
        self._submit(self.teacher_b, self.school_b, self.class_b, linked_b,
                     self.subject_b, [(self.student_b1, 60)])
        self.client.force_login(self.head)
        self.client.post(reverse("group_joint_exam_action", args=[exam.pk, "approve_all"]))

        url = reverse("group_joint_exam_detail", args=[exam.pk])
        page = self.client.get(url, {"campus": self.school_a.pk})
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Campus filter")
        self.assertEqual(len(page.context["monitoring"]["rows"]), 1)
        self.assertEqual(
            page.context["monitoring"]["rows"][0]["school"].pk, self.school_a.pk)
        learner_schools = {
            row["school"].pk for row in page.context["results"]["learner_rows"]
        }
        self.assertEqual(learner_schools, {self.school_a.pk})
        self.assertContains(page, f"?campus={self.school_a.pk}")

        export = self.client.get(
            reverse("group_joint_exam_export", args=[exam.pk, "results", "xlsx"]),
            {"campus": self.school_a.pk},
        )
        self.assertEqual(export.status_code, 200)
        workbook = load_workbook(BytesIO(export.content))
        values = " ".join(
            str(cell.value)
            for sheet in workbook
            for row in sheet.iter_rows()
            for cell in row
            if cell.value is not None
        )
        self.assertIn("Alpha One", values)
        self.assertNotIn("Beta One", values)

        # Actions keep the selected campus filter on the next page.
        action = self.client.post(
            reverse("group_joint_exam_action", args=[exam.pk, "close"]),
            {"scope_campus": self.school_a.pk},
        )
        self.assertEqual(action.status_code, 302)
        self.assertIn(f"campus={self.school_a.pk}", action["Location"])

    def test_create_joint_exam_with_own_grading_system_without_touching_school(self):
        from . import grading
        from .models import GradingSystem

        grading.ensure_builtin_templates()
        descriptor = GradingSystem.objects.get(
            school__isnull=True, name="Descriptor-Based (Performance Levels)")
        cbc = GradingSystem.objects.get(
            school__isnull=True, name="Kenyan CBC (Competency-Based)")
        admin = self._admin(self.school_a, "gradingadmin")
        school_system = grading.duplicate_for_school(cbc, self.school_a, admin)
        grading.activate_system(school_system, admin)
        self.assertEqual(
            grading.get_active_system(self.school_a).pk, school_system.pk)

        self.client.force_login(self.head)
        response = self.client.post(reverse("group_joint_exams"), {
            "name": "Descriptor Mock", "exam_type": "mock", "year": "2026",
            "term_name": "Term 2", "max_score": "100",
            "campuses": [str(self.school_a.pk)],
            "subjects": ["Mathematics"],
            "grading_system": str(descriptor.pk),
        })
        self.assertEqual(response.status_code, 302)
        exam = GroupExam.objects.get(group=self.group, name="Descriptor Mock")
        self.assertEqual(exam.grading_system_id, descriptor.pk)

        # The campus grading system the school chose is unchanged.
        self.assertEqual(
            grading.get_active_system(self.school_a).pk, school_system.pk)
        self.assertEqual(
            set(system.pk for system in GradingSystem.objects.filter(
                school=self.school_a, status="active")),
            {school_system.pk},
        )

        scale = joint_exams.grade_scale(exam)
        self.assertEqual([b["code"] for b in scale], ["EXC", "MET", "APP", "BLW"])
        self.assertEqual(joint_exams.joint_grade(60, exam)["code"], "MET")
        self.assertTrue(joint_exams.joint_grade(60, exam)["pass"])
        # Another joint exam with no choice still uses the default A-E scale.
        default_exam = self._create()
        self.assertIsNone(default_exam.grading_system_id)
        self.assertEqual(
            [b["code"] for b in joint_exams.grade_scale(default_exam)][:2],
            ["A", "A-"],
        )

    def test_outsider_cannot_open_another_groups_exam(self):
        exam = self._create()
        other_group = SchoolGroup.objects.create(name="Other Group", group_type="chain")
        other_head = User.objects.create_user(
            username="otherhead", password="pass", role="group_admin",
            school_group=other_group,
        )
        self.client.force_login(other_head)
        response = self.client.get(reverse("group_joint_exam_detail", args=[exam.pk]))
        self.assertEqual(response.status_code, 404)
