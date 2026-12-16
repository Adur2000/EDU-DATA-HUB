"""End-to-end tests for the teacher-portal build (Parts 1-12)."""
from decimal import Decimal
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone

from .portal import portal_nav
from .models import (
    School, SchoolClass, Subject, Student, Teacher, Exam, Result, Stream,
    Attendance, TeacherAttendance, LearningMaterial, MarkEntry, MarkEntryBatch,
    ResultPublication, SchoolEvent, SchoolFeatureAccess, SchoolSubscription,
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


class SchoolCalendarTests(TestCase):
    """The Calendar sidebar entry must open the school calendar, not EduSport."""

    def setUp(self):
        self.school = make_school("CAL01", "Calendar Academy")
        self.admin = make_admin(self.school)
        self.teacher_user = make_teacher_user(self.school, username="cal_teacher")
        self.teacher = make_teacher(
            self.school, user=self.teacher_user, name="Calendar Teacher",
        )
        self.event = SchoolEvent.objects.create(
            school=self.school, title="Term 2 Closing Day",
            description="School closes at noon",
            event_date=timezone.now(), created_by=self.admin,
        )

    def test_school_admin_sidebar_points_at_school_calendar(self):
        self.client.force_login(self.admin)
        body = self.client.get(reverse("school_admin_dashboard")).content.decode()
        self.assertIn(f'href="{reverse("school_calendar")}"', body)
        self.assertNotIn("panel=calendar", body)

    def test_school_calendar_renders_events_for_admin_and_teacher(self):
        for user in (self.admin, self.teacher_user):
            self.client.force_login(user)
            response = self.client.get(reverse("school_calendar"))
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "School Calendar")
            self.assertContains(response, self.event.title)

    def test_calendar_feed_is_scoped_to_the_school(self):
        other = make_school("CAL02", "Other Academy")
        SchoolEvent.objects.create(
            school=other, title="Other School Event", event_date=timezone.now(),
        )
        self.client.force_login(self.teacher_user)
        payload = self.client.get(reverse("calendar_events")).json()
        titles = {row["title"] for row in payload}
        self.assertIn(self.event.title, titles)
        self.assertNotIn("Other School Event", titles)

    def test_admin_opens_add_event_form(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("add_event"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Add school event")
        self.assertContains(response, 'name="title"')

    def test_admin_sees_validation_errors_when_add_form_is_invalid(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse("add_event"), {
            "title": "", "date": "not-a-date",
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Add school event")

    def test_admin_can_add_and_teacher_sees_the_school_event(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse("add_event"), {
            "title": "Sports Day", "description": "Track and field",
            "date": "2026-12-04",
        })
        self.assertRedirects(response, reverse("school_calendar"))
        event = SchoolEvent.objects.get(school=self.school, title="Sports Day")
        self.assertEqual(timezone.localtime(event.event_date).date(), date(2026, 12, 4))

        self.client.force_login(self.teacher_user)
        self.assertContains(
            self.client.get(reverse("school_calendar")), "Sports Day",
        )
        denied = self.client.post(reverse("add_event"), {
            "title": "Teacher Event", "date": "2026-12-05",
        })
        self.assertRedirects(denied, reverse("school_calendar"))
        self.assertFalse(SchoolEvent.objects.filter(title="Teacher Event").exists())

    def test_teacher_portal_nav_includes_school_calendar(self):
        labels = [item["label"] for item in portal_nav("teacher", self.teacher_user)]
        self.assertIn("School Calendar", labels)
        staff_nav = portal_nav("staff", self.teacher_user)
        self.assertIn("School Calendar", [item["label"] for item in staff_nav])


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

    def test_lessons_tab_shows_only_adopted_lesson_plans(self):
        from modules.curriculum.models import LessonPlan
        subject = Subject.objects.create(school=self.school, name="Mathematics")
        klass = SchoolClass.objects.create(
            name="Grade 7", school=self.school, teacher=self.teacher)
        draft = LessonPlan.objects.create(
            school=self.school, teacher=self.tuser, school_class=klass,
            subject=subject, lesson_date=date(2026, 12, 1),
            title="Draft lesson plan", status="draft",
        )
        submitted = LessonPlan.objects.create(
            school=self.school, teacher=self.tuser, school_class=klass,
            subject=subject, lesson_date=date(2026, 12, 2),
            title="Submitted lesson plan", status="submitted",
        )
        adopted = LessonPlan.objects.create(
            school=self.school, teacher=self.tuser, school_class=klass,
            subject=subject, lesson_date=date(2026, 12, 3),
            title="Adopted lesson plan", status="approved",
        )
        r = self.client.get(reverse("teacher_materials") + "?tab=lessons")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, adopted.title)
        self.assertNotContains(r, draft.title)
        self.assertNotContains(r, submitted.title)
        self.assertEqual(list(r.context["lessons"]), [adopted])

    def test_memos_stay_unread_until_opened(self):
        memo = LearningMaterial.objects.create(
            title="Staff Meeting Friday", material_type="memo",
            file="learning_materials/x.pdf", school=self.school,
            uploaded_by=self.tuser,
        )
        r = self.client.get(reverse("teacher_materials") + "?tab=memos")
        self.assertNotIn(memo.id, r.context["memo_read_ids"])
        self.assertContains(r, 'tm-badge unread')
        self.assertFalse(memo.read_receipts.filter(teacher=self.tuser).exists())

        self.client.get(reverse("teacher_material_download", args=["memo", memo.id]))
        self.assertTrue(memo.read_receipts.filter(teacher=self.tuser).exists())
        r = self.client.get(reverse("teacher_materials") + "?tab=memos")
        self.assertIn(memo.id, r.context["memo_read_ids"])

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
        self.assertTrue(memo.read_receipts.filter(teacher=self.tuser).exists())

    def test_approved_scheme_and_lesson_download_and_view(self):
        from .models import AcademicYear, Term
        from modules.curriculum.models import (
            Curriculum, CurriculumLevel, Grade, LessonPlan, SchemeOfWork,
        )
        year = AcademicYear.objects.create(school=self.school, name="2026")
        term = Term.objects.create(
            school=self.school, academic_year=year, name="Term 1",
        )
        curriculum = Curriculum.objects.create(name="CBC", code="cbc-mat")
        level = CurriculumLevel.objects.create(curriculum=curriculum, name="Basic")
        grade = Grade.objects.create(level=level, name="Grade 7", code="grade-7")
        subject = Subject.objects.create(school=self.school, name="Integrated Science")
        klass = SchoolClass.objects.create(
            name="Grade 7 East", school=self.school, teacher=self.teacher,
        )
        scheme = SchemeOfWork.objects.create(
            school=self.school, teacher=self.tuser, academic_year=year,
            term=term, grade=grade, subject=subject,
            title="Integrated Science Scheme", status="approved",
            approved_at=timezone.now(),
        )
        lesson = LessonPlan.objects.create(
            school=self.school, teacher=self.tuser, school_class=klass,
            subject=subject, lesson_date=date(2026, 12, 3),
            title="Integrated Science Lesson", status="approved",
        )
        # The page shows a View button next to Download.
        page = self.client.get(reverse("teacher_materials") + "?tab=schemes")
        self.assertContains(page, "?view=1")
        page = self.client.get(reverse("teacher_materials") + "?tab=lessons")
        self.assertContains(page, "?view=1")

        url = reverse("teacher_material_download", args=["scheme", scheme.id])
        download = self.client.get(url)
        self.assertEqual(download.status_code, 200)
        self.assertIn("wordprocessingml.document", download["Content-Type"])
        self.assertIn("attachment", download["Content-Disposition"])
        view = self.client.get(url + "?view=1")
        self.assertEqual(view.status_code, 200)
        self.assertEqual(view["Content-Type"], "application/pdf")
        self.assertIn("inline", view["Content-Disposition"])

        url = reverse("teacher_material_download", args=["lesson", lesson.id])
        download = self.client.get(url)
        self.assertEqual(download.status_code, 200)
        self.assertIn("wordprocessingml.document", download["Content-Type"])
        view = self.client.get(url + "?view=1")
        self.assertEqual(view.status_code, 200)
        self.assertEqual(view["Content-Type"], "application/pdf")

        # A draft scheme is not served from the teacher portal.
        draft = SchemeOfWork.objects.create(
            school=self.school, teacher=self.tuser, academic_year=year,
            term=term, grade=grade, subject=subject,
            title="Draft Scheme", status="draft",
        )
        draft_view = self.client.get(
            reverse("teacher_material_download", args=["scheme", draft.id])
        )
        self.assertEqual(draft_view.status_code, 404)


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
        today = timezone.localdate()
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
            "class": self.klass.id, "date": timezone.localdate().isoformat(),
            "status_" + str(self.students[0].id): "Present"})
        self.assertEqual(Attendance.objects.filter(date=timezone.localdate()).count(), 0)

    def test_admin_overview(self):
        Attendance.objects.create(student=self.students[0], status="Present", date=timezone.localdate())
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

    def _assert_persistent(self, url, follow=False):
        r = self.client.get(url, follow=follow)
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

    def test_legacy_dashboard_redirects_to_portal(self):
        """Teachers opening /dashboard/ must land on the portal, never the
        removed legacy Teacher Panel."""
        r = self.client.get(reverse("dashboard"))
        self.assertRedirects(r, reverse("teacher_dashboard"))
        body = self.client.get(reverse("dashboard"), follow=True).content.decode()
        self.assertNotIn("Quick Result Actions", body)
        self.assertNotIn("Teacher Panel", body)

    def test_portal_pages_keep_sidebar(self):
        for name in (
            "teacher_dashboard", "teacher_marks_entry", "teacher_marks_results",
            "teacher_report_cards", "teacher_attendance_tabs", "teacher_materials",
            "teacher_settings",
        ):
            self._assert_persistent(reverse(name))

    def test_legacy_pages_keep_sidebar(self):
        for name in (
            "send_message", "attendance_report",
        ):
            self._assert_persistent(reverse(name))

    def test_legacy_notifications_redirect_to_private_communication(self):
        # The school-wide notification feed is private to admins now.
        r = self.client.get(reverse("notifications"))
        self.assertRedirects(r, reverse("teacher_communication"))
        self._assert_persistent(reverse("notifications"), follow=True)

    def test_teacher_sidebar_exposes_upload_marks(self):
        body = self._assert_persistent(reverse("teacher_dashboard"))
        self.assertIn("Upload Marks", body)
        self.assertIn(reverse("upload_marks"), body)

    def test_timetable_grid_keeps_sidebar(self):
        self._assert_persistent(reverse("timetable_grid"))

    def test_manage_exams_keeps_sidebar(self):
        self._assert_persistent(reverse("manage_exams"))

    def test_module_dashboards_keep_sidebar(self):
        # Library redirects teachers to its Academic hub — follow it and
        # assert the sidebar on the destination page.
        for name, ns in (
            ("dashboard", "module_sports"),
            ("dashboard", "module_transport"),
            ("dashboard", "module_library"),
            ("discipline_management", None),
        ):
            url = reverse(f"{ns}:{name}") if ns else reverse(name)
            self._assert_persistent(url, follow=True)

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


class TeacherAnalyticsPageTests(TestCase):
    """The Analytics nav item serves the teacher analytics page (real
    averages/attendance for my classes), not the attendance records page."""

    def setUp(self):
        self.school = make_school()
        self.user = make_teacher_user(self.school)
        self.teacher = make_teacher(self.school, user=self.user)
        self.teacher.email = self.user.email
        self.teacher.save()
        self.klass = SchoolClass.objects.create(
            name="Form 2", school=self.school, teacher=self.teacher)
        self.subject = Subject.objects.create(school=self.school, name="Biology")
        self.teacher.subjects.add(self.subject)
        self.exam = Exam.objects.create(name="Mid Term", year=2026, school=self.school)
        s = Student.objects.create(school=self.school, student_id="AN001",
                                   name="Ana Lytics", student_class=self.klass)
        MarkEntry.objects.create(
            exam=self.exam, student=s, subject=self.subject,
            school_class=self.klass, teacher=self.user, score="75", status="approved")
        self.client = Client()
        self.client.force_login(self.user)

    def test_analytics_page_renders_real_data(self):
        r = self.client.get(reverse("teacher_analytics"))
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertIn("Analytics", body)
        self.assertIn("Ana Lytics", body)          # top/support lists from real marks
        self.assertIn("portal-sidebar", body)       # persistent shell

    def test_nav_points_to_analytics_not_attendance(self):
        nav = portal_nav("teacher", self.user)
        analytics = [i for i in nav if i["label"] == "Analytics"]
        self.assertEqual(len(analytics), 1)
        # Analytics is permission-gated: the teacher in this setUp has no
        # can_view_analytics grant, so the nav shows the visible-but-locked
        # Access-Denied link instead of the analytics page.
        self.assertIn(analytics[0]["url"], [reverse("teacher_analytics"),
                                            reverse("module_locked", kwargs={"key": "analytics"})])
        self.assertTrue(analytics[0].get("locked", False) or
                        analytics[0]["url"] == reverse("teacher_analytics"))

    def test_other_roles_blocked(self):
        admin = make_admin(self.school, username="anax")
        c = Client()
        c.force_login(admin)
        r = c.get(reverse("teacher_analytics"))
        self.assertEqual(r.status_code, 302)


class TeacherCreateAdminApproveTests(TestCase):
    """Teachers create; admins approve — enforced server-side."""

    def setUp(self):
        self.school = make_school()
        self.admin = make_admin(self.school, username="appr1")
        self.tuser = make_teacher_user(self.school, username="appr2")
        self.teacher = make_teacher(self.school, user=self.tuser)
        self.teacher.email = self.tuser.email
        self.teacher.save()
        tp = self.teacher.teacherpermission
        for f in tp._meta.get_fields():
            if f.name.startswith("can_"):
                setattr(tp, f.name, True)
        tp.save()
        self.tclient = Client(); self.tclient.force_login(self.tuser)
        self.aclient = Client(); self.aclient.force_login(self.admin)

    def test_discipline_approve_blocked_for_teacher(self):
        from modules.discipline.models import BehaviorCategory, BehaviorRecord
        cat = BehaviorCategory.objects.create(school=self.school, name="Merit", default_points=2)
        s = Student.objects.create(school=self.school, student_id="AP001", name="Approvee")
        rec = BehaviorRecord.objects.create(
            school=self.school, student=s, category=cat,
            recorded_by=self.tuser, points=2, status="Pending")
        r = self.tclient.get(reverse("module_discipline:approve_record", args=[rec.id]))
        rec.refresh_from_db()
        self.assertEqual(rec.status, "Pending")     # unchanged
        r = self.aclient.get(reverse("module_discipline:approve_record", args=[rec.id]))
        rec.refresh_from_db()
        self.assertEqual(rec.status, "Approved")    # admin can approve

    def test_discipline_probation_blocked_for_teacher(self):
        r = self.tclient.post(reverse("module_discipline:probation_add"), {})
        self.assertEqual(r.status_code, 302)  # redirect with error, not created
        from modules.discipline.models import ProbationRecord
        self.assertEqual(ProbationRecord.objects.filter(school=self.school).count(), 0)

    def test_sports_equipment_post_blocked_for_teacher(self):
        r = self.tclient.post(reverse("module_sports:equipment"),
                              {"action": "add_item", "name": "Jersey", "quantity": "5"})
        from modules.sports.models import EquipmentItem
        self.assertEqual(EquipmentItem.objects.filter(name="Jersey").count(), 0)

    def test_library_desk_blocked_teacher_allowed_admin(self):
        # Teacher cannot add a book
        self.tclient.post(reverse("module_library:add_book"),
                          {"title": "Blocked Book", "isbn": "1234567890123"})
        from modules.library.models import Book
        self.assertEqual(Book.objects.filter(title="Blocked Book").count(), 0)
        # Superuser librarian can (role defaults to teacher for superusers)
        from django.contrib.auth import get_user_model
        lib = get_user_model().objects.create_superuser(
            username="librarian2", email="lib2@test.local", password="x")
        c = Client(); c.force_login(lib)
        c.post(reverse("module_library:add_book"),
               {"title": "Allowed Book", "isbn": "2234567890123"})
        self.assertTrue(Book.objects.filter(title="Allowed Book").exists())

    def test_teacher_transport_nav_absent(self):
        nav = portal_nav("teacher", self.tuser)
        self.assertNotIn("Transport", [i["label"] for i in nav])


class MarksApprovalFlowTests(TestCase):
    """Teacher submits marks → school admin approves → report cards.

    Regression: submissions lived only in MarkEntryBatch, which the admin's
    approval page never read, and approval never wrote Result rows — so
    approved marks could not reach a report card at all.
    """

    def setUp(self):
        from .models import Notification

        self.Notification = Notification
        self.school = make_school(code="APPR1", name="Approval School")
        self.admin = make_admin(self.school, username="appr-admin")
        self.tuser = make_teacher_user(self.school, username="appr-teacher")
        self.teacher = make_teacher(self.school, user=self.tuser, name="Mikelo O")
        self.klass = SchoolClass.objects.create(
            name="Grade 9", school=self.school, teacher=self.teacher)
        self.subject = Subject.objects.create(school=self.school, name="English")
        self.teacher.subjects.add(self.subject)
        self.teacher.classes.add(self.klass)
        self.exam = Exam.objects.create(name="End Year Exam", year=2026, school=self.school)
        self.students = [
            Student.objects.create(school=self.school, student_id=f"A{i:03d}",
                                   name=f"Learner {i}", student_class=self.klass)
            for i in range(3)
        ]

    def _submit(self, scores=(70, 55, 90)):
        data = {
            "class": self.klass.id, "exam": self.exam.id, "subject": self.subject.id,
            "action": "submit",
        }
        for student, score in zip(self.students, scores):
            data[f"score_{student.id}"] = str(score)
        c = Client(); c.force_login(self.tuser)
        c.post(reverse("teacher_marks_entry"), data)
        return MarkEntryBatch.objects.get(
            school_class=self.klass, exam=self.exam, subject=self.subject)

    def test_submission_appears_on_the_admin_approval_page(self):
        self._submit()
        c = Client(); c.force_login(self.admin)
        resp = c.get(reverse("approval_dashboard"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Teacher Mark Submissions")
        self.assertContains(resp, "awaiting approval")
        self.assertContains(resp, "English")
        self.assertContains(resp, "Mikelo O")
        self.assertEqual(resp.context["pending_batch_count"], 1)

    def test_submission_notifies_the_school_admin(self):
        self._submit()
        note = self.Notification.objects.filter(school=self.school).last()
        self.assertIsNotNone(note)
        self.assertIn("awaiting your approval", note.message)
        self.assertIn("English", note.message)

    def test_approval_writes_marks_onto_report_cards(self):
        from .report_cards import build_report_card_context

        batch = self._submit()
        c = Client(); c.force_login(self.admin)
        resp = c.post(
            reverse("admin_marks_batch_action", args=[batch.pk, "approve"]))
        self.assertEqual(resp.status_code, 302)

        batch.refresh_from_db()
        self.assertEqual(batch.status, "approved")
        self.assertTrue(all(e.status == "approved" for e in batch.entries.all()))

        results = Result.objects.filter(exam=self.exam, subject=self.subject)
        self.assertEqual(results.count(), 3)
        self.assertEqual(
            sorted(results.values_list("marks", flat=True)), [55.0, 70.0, 90.0])
        self.assertTrue(all(r.submitted_by_id == self.tuser.id for r in results))

        # …and the report card built for the learner now has subject rows.
        card = build_report_card_context(self.students[0], self.exam, self.school)
        self.assertEqual(len(card["rows"]), 1)
        self.assertEqual(card["rows"][0]["marks"], 70)

    def test_approval_does_not_leave_a_second_pending_approval(self):
        from .models import ResultApproval

        batch = self._submit()
        c = Client(); c.force_login(self.admin)
        c.post(reverse("admin_marks_batch_action", args=[batch.pk, "approve"]))
        self.assertEqual(
            ResultApproval.objects.filter(status="pending").count(), 0)

    def test_pending_submission_shows_student_details(self):
        """The admin approves people, not tally marks: names and scores on page."""
        self._submit(scores=(70, 55, 90))
        c = Client(); c.force_login(self.admin)
        resp = c.get(reverse("approval_dashboard"))
        body = resp.content.decode()
        for student, score in zip(self.students, (70, 55, 90)):
            self.assertIn(student.name, body)
            self.assertIn(student.student_id, body)
            self.assertIn(str(score), body)

    def test_approved_marks_appear_in_the_exam_results_list(self):
        """Exam Results only reads approved ResultApprovals — approval must
        leave one behind or the marks stay invisible after being approved."""
        from .models import ResultApproval

        batch = self._submit()
        c = Client(); c.force_login(self.admin)
        c.post(reverse("admin_marks_batch_action", args=[batch.pk, "approve"]))

        results = Result.objects.filter(exam=self.exam, subject=self.subject)
        self.assertEqual(results.count(), 3)
        self.assertEqual(
            ResultApproval.objects.filter(
                result__in=results, status="approved").count(), 3)

        resp = c.get(reverse("exam_history"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn(self.students[0].name, body)
        self.assertIn("70.0", body)

        # …with the date it was approved, not a blank cell.
        approval = ResultApproval.objects.filter(
            result__student=self.students[0], status="approved").get()
        approved_on = timezone.localtime(approval.approved_at).strftime("%d %b %Y")
        self.assertIn(approved_on, body)

    def test_bulk_approve_syncs_every_batch(self):
        batch = self._submit()
        c = Client(); c.force_login(self.admin)
        resp = c.post(reverse("admin_marks_bulk_approve"), {"batch": [batch.pk]})
        self.assertEqual(resp.status_code, 302)
        batch.refresh_from_db()
        self.assertEqual(batch.status, "approved")
        self.assertEqual(
            Result.objects.filter(exam=self.exam, subject=self.subject).count(), 3)

    def test_returned_batch_writes_no_marks(self):
        batch = self._submit()
        c = Client(); c.force_login(self.admin)
        c.post(reverse("admin_marks_batch_action", args=[batch.pk, "return"]))
        batch.refresh_from_db()
        self.assertEqual(batch.status, "returned")
        self.assertEqual(
            Result.objects.filter(exam=self.exam, subject=self.subject).count(), 0)

    def test_approval_updates_marks_that_already_exist(self):
        Result.objects.create(
            school=self.school, student=self.students[0], subject=self.subject,
            exam=self.exam, marks=10.0,
        )
        batch = self._submit(scores=(70, 55, 90))
        c = Client(); c.force_login(self.admin)
        c.post(reverse("admin_marks_batch_action", args=[batch.pk, "approve"]))
        self.assertEqual(
            Result.objects.get(
                student=self.students[0], subject=self.subject, exam=self.exam
            ).marks,
            70.0,
        )
        self.assertEqual(
            Result.objects.filter(exam=self.exam, subject=self.subject).count(), 3)


class TeacherCommunicationPrivacyTests(TestCase):
    """The merged Communication page is private and never school-wide."""

    def setUp(self):
        from modules.communication.models import (
            Conversation, ConversationMember, Notification,
        )

        self.school = make_school(code="COMM1")
        self.teacher_user = make_teacher_user(self.school, username="commteacher")
        self.other_user = make_teacher_user(self.school, username="otherteacher")
        self.client = Client()
        self.client.force_login(self.teacher_user)

        self.own_conv = Conversation.objects.create(
            school=self.school, title="My private conversation",
            created_by=self.teacher_user,
        )
        ConversationMember.objects.create(
            conversation=self.own_conv, user=self.teacher_user,
            last_seen=timezone.now(),
        )
        self.other_conv = Conversation.objects.create(
            school=self.school, title="Other teacher private chat",
            created_by=self.other_user,
        )
        ConversationMember.objects.create(
            conversation=self.other_conv, user=self.other_user,
            last_seen=timezone.now(),
        )

        self.own_notice = Notification.objects.create(
            school=self.school, user=self.teacher_user,
            title="My personal notice", body="Only for me.",
        )
        self.other_notice = Notification.objects.create(
            school=self.school, user=self.other_user,
            title="Other teacher notice", body="Not for me.",
        )

    def test_page_shows_only_own_messages_and_notifications(self):
        resp = self.client.get(reverse("teacher_communication"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "My private conversation")
        self.assertContains(resp, "My personal notice")
        self.assertNotContains(resp, "Other teacher private chat")
        self.assertNotContains(resp, "Other teacher notice")

    def test_mark_all_read_only_touches_my_notifications(self):
        self.client.post(reverse("module_communication:notifications_mark_all_read"))
        self.own_notice.refresh_from_db()
        self.other_notice.refresh_from_db()
        self.assertTrue(self.own_notice.is_read)
        self.assertFalse(self.other_notice.is_read)

    def test_legacy_school_notification_feed_redirects_teacher(self):
        resp = self.client.get(reverse("notifications"))
        self.assertRedirects(resp, reverse("teacher_communication"))

    def test_admin_dashboard_redirects_teacher_to_private_page(self):
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"end_date": date.today() + timedelta(days=30), "is_active": True},
        )
        resp = self.client.get(reverse("module_communication:dashboard"))
        self.assertRedirects(resp, reverse("teacher_communication"))

    def test_sidebar_has_one_communication_entry(self):
        labels = [item["label"] for item in portal_nav("teacher", self.teacher_user)]
        self.assertIn("Communication", labels)
        self.assertNotIn("Notifications", labels)
        self.assertNotIn("Messages", labels)
        self.assertEqual(labels.count("Communication"), 1)
