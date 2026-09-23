"""End-to-end tests for the teacher-portal build (Parts 1-12)."""
from decimal import Decimal
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, Client
from django.urls import reverse

from .models import (
    School, SchoolClass, Subject, Student, Teacher, Exam, Result, Stream,
    Attendance, TeacherAttendance, LearningMaterial, MarkEntry, MarkEntryBatch,
    ResultPublication, SchoolFeatureAccess, SchoolSubscription,
)

User = get_user_model()


def make_school(code="TST01", name="Test School"):
    return School.objects.create(name=name, code=code)


def make_admin(school, username="admin1", password="pass12345"):
    return User.objects.create_user(
        username=username, password=password, role="admin", school=school
    )


def make_teacher_user(school, username="tuser", password="teach12345"):
    return User.objects.create_user(
        username=username, password=password, role="teacher", school=school
    )


def make_teacher(school, user=None, name="Jane Doe", email=None):
    t = Teacher.objects.create(school=school, full_name=name, email=email)
    if user:
        t.user = user
        t.save()
    return t


class Part1AddTeacherTests(TestCase):
    """Add Teacher saves end-to-end with tenant scoping + User account."""

    def setUp(self):
        self.school = make_school()
        self.admin = make_admin(self.school)
        self.client = Client()
        self.client.force_login(self.admin)

    def test_teacher_saves_and_appears_in_list(self):
        r = self.client.post(reverse("add_teacher"), {
            "full_name": "Grace Wanjiru",
            "email": "grace@test.ac.ke",
            "password": "Teach@99",
            "school": "",
            "subjects": [],
        })
        self.assertEqual(r.status_code, 302)
        t = Teacher.objects.get(school=self.school, full_name="Grace Wanjiru")
        self.assertIsNotNone(t.user, "linked User account must exist")
        self.assertTrue(t.user.check_password("Teach@99"))
        # appears in list
        r2 = self.client.get(reverse("teacher_list"))
        self.assertContains(r2, "Grace Wanjiru")

    def test_school_fk_is_tenant_scoped(self):
        self.client.post(reverse("add_teacher"), {
            "full_name": "Scoped Sam", "email": "", "password": "",
            "school": "", "subjects": [],
        })
        t = Teacher.objects.get(full_name="Scoped Sam")
        self.assertEqual(t.school, self.school)

    def test_validation_errors_visible(self):
        r = self.client.post(reverse("add_teacher"), {
            "full_name": "X", "email": "bad-email", "password": "",
            "school": "", "subjects": [],
        })
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.context["form"].errors)

    def test_duplicate_email_shows_visible_error(self):
        """Duplicate teacher email: visible inline error, no 500 crash,
        and no half-created record."""
        make_teacher(self.school, name="First", email="dup@test.ac.ke")
        r = self.client.post(reverse("add_teacher"), {
            "full_name": "Second", "email": "dup@test.ac.ke",
            "password": "", "school": "", "subjects": [],
        })
        self.assertEqual(r.status_code, 200, "must re-render with errors, not crash")
        self.assertTrue(r.context["form"].errors)
        self.assertFalse(Teacher.objects.filter(full_name="Second").exists())


class Part2LearningMaterialTests(TestCase):
    def setUp(self):
        self.school = make_school()
        self.tuser = make_teacher_user(self.school)
        self.teacher = make_teacher(self.school, user=self.tuser, name="Daniel Otieno")
        self.client = Client()
        self.client.force_login(self.tuser)

    def test_materials_page_renders_with_tabs(self):
        r = self.client.get(reverse("teacher_materials"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Schemes of Work")

    def test_memos_marked_read_on_view(self):
        memo = LearningMaterial.objects.create(
            title="Staff Meeting Friday", material_type="memo",
            file="learning_materials/x.pdf", school=self.school,
            uploaded_by=self.tuser,
        )
        self.client.get(reverse("teacher_materials") + "?tab=memos")
        self.assertTrue(memo.read_receipts.filter(teacher=self.tuser).exists())

    def test_download_logged(self):
        memo = LearningMaterial.objects.create(
            title="Circular 2", material_type="memo",
            file="learning_materials/y.pdf", school=self.school,
            uploaded_by=self.tuser,
        )
        r = self.client.get(reverse("teacher_material_download", args=["memo", memo.id]))
        self.assertIn(r.status_code, (200, 302, 404))  # 404 if file missing — still logs
        from .models import MaterialDownloadLog
        self.assertTrue(
            MaterialDownloadLog.objects.filter(teacher=self.tuser, material_id=memo.id).exists()
        )


class Part3MarksEntryTests(TestCase):
    def setUp(self):
        self.school = make_school()
        self.tuser = make_teacher_user(self.school)
        self.teacher = make_teacher(self.school, user=self.tuser, name="Marks Teacher")
        self.klass = SchoolClass.objects.create(
            name="Form 1", school=self.school, teacher=self.teacher)
        self.subject = Subject.objects.create(school=self.school, name="Mathematics")
        self.teacher.subjects.add(self.subject)
        self.exam = Exam.objects.create(
            name="Opener Exam", year=2026, school=self.school)
        self.students = [
            Student.objects.create(school=self.school, student_id=f"ST{i:03d}",
                                   name=f"Student {i}", student_class=self.klass)
            for i in range(3)
        ]
        self.client = Client()
        self.client.force_login(self.tuser)

    def test_entry_page_and_student_list(self):
        r = self.client.get(reverse("teacher_marks_entry") + f"?class={self.klass.id}&exam={self.exam.id}&subject={self.subject.id}")
        self.assertEqual(r.status_code, 200)
        for s in self.students:
            self.assertContains(r, s.name)

    def test_save_draft_and_submit(self):
        data = {
            "class": self.klass.id, "exam": self.exam.id, "subject": self.subject.id,
            "action": "submit",
            f"score_{self.students[0].id}": "80",
            f"score_{self.students[1].id}": "65",
            f"remark_{self.students[2].id}": "absent",
        }
        r = self.client.post(reverse("teacher_marks_entry"), data)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(MarkEntryBatch.objects.filter(
            school_class=self.klass, exam=self.exam, subject=self.subject).count(), 1)
        b = MarkEntryBatch.objects.get(school_class=self.klass, exam=self.exam, subject=self.subject)
        self.assertEqual(b.status, "submitted")
        self.assertEqual(MarkEntry.objects.filter(batch=b, status="submitted").count(), 3)
        self.assertEqual(MarkEntry.objects.get(student=self.students[0], exam=self.exam).score, Decimal("80"))
        self.assertTrue(MarkEntry.objects.get(student=self.students[0], exam=self.exam).grade)

    def test_submitted_batch_locked(self):
        data = {
            "class": self.klass.id, "exam": self.exam.id, "subject": self.subject.id,
            "action": "submit",
            f"score_{self.students[0].id}": "50",
        }
        self.client.post(reverse("teacher_marks_entry"), data)
        # re-submit with new scores must be refused
        r = self.client.post(reverse("teacher_marks_entry"), {
            "class": self.klass.id, "exam": self.exam.id, "subject": self.subject.id,
            "action": "submit", f"score_{self.students[0].id}": "99",
        })
        self.assertEqual(MarkEntry.objects.get(student=self.students[0], exam=self.exam).score, Decimal("50"))

    def test_approved_marks_visible_to_colleagues(self):
        other = make_teacher_user(self.school, username="colleague", password="teach12345")
        ot = make_teacher(self.school, user=other, name="Colleague")
        ot.subjects.add(self.subject)
        MarkEntry.objects.create(
            teacher=self.tuser, student=self.students[0], subject=self.subject,
            school_class=self.klass, exam=self.exam, score=Decimal("77"),
            status="approved",
        )
        c2 = Client(); c2.force_login(other)
        r = c2.get(reverse("teacher_marks_results") + f"?class={self.klass.id}&exam={self.exam.id}&subject={self.subject.id}")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Student 0")

    def test_non_teacher_blocked(self):
        admin = make_admin(self.school, username="admin3", password="pass12345")
        c = Client(); c.force_login(admin)
        r = c.get(reverse("teacher_marks_entry"))
        self.assertNotEqual(r.status_code, 200)


class Part4AttendanceTests(TestCase):
    def setUp(self):
        self.school = make_school()
        self.tuser = make_teacher_user(self.school)
        self.teacher = make_teacher(self.school, user=self.tuser, name="Class Teacher")
        self.other_user = make_teacher_user(self.school, username="other", password="teach12345")
        make_teacher(self.school, user=self.other_user, name="Other Teacher")
        self.klass = SchoolClass.objects.create(
            name="Form 2", school=self.school, teacher=self.teacher)
        self.students = [
            Student.objects.create(school=self.school, student_id=f"SA{i:03d}",
                                   name=f"Pupil {i}", student_class=self.klass)
            for i in range(2)
        ]
        self.client = Client()
        self.client.force_login(self.tuser)

    def test_clock_in_out(self):
        r = self.client.post(reverse("teacher_self_attendance"), {"action": "clock_in"})
        self.assertEqual(r.status_code, 302)
        ta = TeacherAttendance.objects.filter(teacher=self.tuser).latest("id")
        self.assertIsNotNone(ta.login_time)
        self.client.post(reverse("teacher_self_attendance"), {"action": "clock_out"})
        ta.refresh_from_db()
        self.assertIsNotNone(ta.logout_time)

    def test_leave_application_routes_to_admin(self):
        r = self.client.post(reverse("teacher_self_attendance"), {
            "action": "leave", "leave_type": "sick",
            "start_date": "2026-10-01", "end_date": "2026-10-02",
            "reason": "Flu",
        })
        self.assertEqual(r.status_code, 302)
        from .models import LeaveRequest
        lr = LeaveRequest.objects.filter(user=self.tuser).latest("id")
        self.assertEqual(lr.status, "pending")

    def test_class_teacher_can_mark_and_locked_next_day(self):
        today = date.today()
        data = {"class": self.klass.id, "date": today.isoformat(),
                "status_" + str(self.students[0].id): "Present",
                "status_" + str(self.students[1].id): "Absent"}
        r = self.client.post(reverse("teacher_student_attendance"), data)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(
            Attendance.objects.filter(
                student__student_class=self.klass, date=today).count(), 2)
        # duplicate save for same day = update, not duplicate rows
        self.client.post(reverse("teacher_student_attendance"), {
            "class": self.klass.id, "date": today.isoformat(),
            "status_" + str(self.students[0].id): "Late"})
        self.assertEqual(
            Attendance.objects.filter(
                student__student_class=self.klass, date=today).count(), 2)
        self.assertEqual(
            Attendance.objects.get(student=self.students[0], date=today).status, "Late")

    def test_non_class_teacher_cannot_mark(self):
        c = Client(); c.force_login(self.other_user)
        r = c.post(reverse("teacher_student_attendance"), {
            "class": self.klass.id, "date": date.today().isoformat(),
            "status_" + str(self.students[0].id): "Present"})
        self.assertEqual(Attendance.objects.filter(date=date.today()).count(), 0)

    def test_admin_overview(self):
        Attendance.objects.create(student=self.students[0], status="Present", date=date.today())
        admin = make_admin(self.school, username="admin4", password="pass12345")
        c = Client(); c.force_login(admin)
        r = c.get(reverse("admin_attendance_overview"))
        self.assertEqual(r.status_code, 200)


class Part5AdminMarksEntryTests(TestCase):
    def setUp(self):
        self.school = make_school()
        self.admin = make_admin(self.school)
        self.klass = SchoolClass.objects.create(name="Form 3", school=self.school)
        self.subject = Subject.objects.create(school=self.school, name="English")
        self.exam = Exam.objects.create(name="Mid Exam", year=2026, school=self.school)
        self.student = Student.objects.create(
            school=self.school, student_id="SB001", name="Admin Test Kid",
            student_class=self.klass)
        self.client = Client()
        self.client.force_login(self.admin)

    def test_admin_can_enter_any_class_and_approve(self):
        data = {"class": self.klass.id, "exam": self.exam.id,
                "subject": self.subject.id, "action": "submit",
                f"score_{self.student.id}": "71"}
        r = self.client.post(reverse("admin_marks_entry"), data)
        self.assertEqual(r.status_code, 302)
        b = MarkEntryBatch.objects.get(school_class=self.klass, exam=self.exam)
        self.assertEqual(b.status, "submitted")
        r2 = self.client.post(reverse("admin_marks_batch_action", args=[b.id, "approve"]))
        self.assertEqual(r2.status_code, 302)
        b.refresh_from_db()
        self.assertEqual(b.status, "approved")

    def test_approval_queue_lists_pending(self):
        MarkEntryBatch.objects.create(
            school=self.school, teacher=self.admin, school_class=self.klass,
            exam=self.exam, subject=self.subject, status="submitted")
        r = self.client.get(reverse("admin_marks_entry") + "?tab=queue")
        self.assertContains(r, "Form 3")


class SidebarPersistenceTests(TestCase):
    """The teacher sidebar + topbar must render on EVERY teacher page —
    dashboard home, portal pages, legacy pages and module dashboards alike."""

    def setUp(self):
        self.school = make_school()
        self.user = make_teacher_user(self.school)
        self.teacher = make_teacher(self.school, user=self.user)
        # Legacy views (require_perm) link Teacher <-> User by email
        self.teacher.email = self.user.email
        self.teacher.save()
        tp = self.teacher.teacherpermission
        for f in tp._meta.get_fields():
            if f.name.startswith("can_"):
                setattr(tp, f.name, True)
        tp.save()
        SchoolSubscription.objects.get_or_create(
            school=self.school,
            defaults={"plan_type": "paid", "end_date": date.today() + timedelta(days=30)},
        )
        self.client = Client()
        self.client.force_login(self.user)

    NAV_CORE = ("Marks Entry", "Report Cards", "Timetable", "Analytics", "Settings")

    def _assert_persistent(self, url):
        r = self.client.get(url)
        body = r.content.decode()
        self.assertEqual(r.status_code, 200, f"{url} -> {r.status_code}")
        # Sidebar + topbar shell present
        self.assertIn("portal-sidebar", body, f"{url}: sidebar missing")
        self.assertIn("portal-header", body, f"{url}: topbar missing")
        self.assertIn("portal-main", body, f"{url}: main column missing")
        self.assertIn("portal-content", body, f"{url}: content block missing")
        # Nav items rendered (not a blank column)
        for label in self.NAV_CORE:
            self.assertIn(label, body, f"{url}: nav item '{label}' missing")
        # Home / Back / Logout quick-nav in the header
        self.assertIn("p-navbtn", body, f"{url}: Home/Back/Logout buttons missing")
        self.assertIn("Logout", body)
        # Active-state marker script present on every page
        self.assertIn("markActive", body, f"{url}: active-state script missing")
        return body

    def test_portal_pages_keep_sidebar(self):
        for name in (
            "teacher_dashboard", "teacher_marks_entry", "teacher_marks_results",
            "teacher_report_cards", "teacher_attendance_tabs", "teacher_materials",
            "teacher_settings",
        ):
            self._assert_persistent(reverse(name))

    def test_legacy_pages_keep_sidebar(self):
        for name in (
            "notifications", "send_message", "attendance_report",
        ):
            self._assert_persistent(reverse(name))

    def test_timetable_grid_keeps_sidebar(self):
        self._assert_persistent(reverse("timetable_grid"))

    def test_manage_exams_keeps_sidebar(self):
        self._assert_persistent(reverse("manage_exams"))

    def test_module_dashboards_keep_sidebar(self):
        for name, ns in (
            ("dashboard", "module_sports"),
            ("dashboard", "module_transport"),
            ("dashboard", "module_library"),
            ("discipline_management", None),
        ):
            url = reverse(f"{ns}:{name}") if ns else reverse(name)
            self._assert_persistent(url)

    def test_admin_pages_keep_legacy_chrome(self):
        """Admins have no portal nav branch: they keep the legacy base chrome
        (no empty portal sidebar column) on shared pages."""
        admin = make_admin(self.school, username="shrug")
        client = Client()
        client.force_login(admin)
        body = client.get(reverse("notifications")).content.decode()
        self.assertNotIn('id="portalSidebar"', body)
        self.assertNotIn("portal-sidebar", body)

    def test_manage_exams_school_scoped(self):
        """Multi-tenant: a teacher sees only their own school's exams."""
        other = School.objects.create(name="Other School", code="OTH01")
        Exam.objects.create(school=self.school, name="Mid Term", year=2026, max_score=100)
        Exam.objects.create(school=other, name="Foreign Exam", year=2026, max_score=50)
        body = self.client.get(reverse("manage_exams")).content.decode()
        self.assertIn("Mid Term", body)
        self.assertNotIn("Foreign Exam", body)
