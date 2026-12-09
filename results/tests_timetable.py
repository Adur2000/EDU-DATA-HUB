"""Timetable grid rendering: weekly break columns and full ten-period days."""

from datetime import date, datetime, time, timedelta
from io import BytesIO

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from pypdf import PdfReader

from .models import (
    School, SchoolClass, Stream, Subject, Teacher, TimeSlot, Timetable,
    TimetableBreak,
)

User = get_user_model()


class TimetableBreakColumnsTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Timetable Academy", code="TTB01")
        self.admin = User.objects.create_user(
            username="tt_admin", password="pass12345",
            role="admin", school=self.school,
        )
        first = datetime.combine(date.today(), time(8, 0))
        for index in range(10):
            TimeSlot.objects.create(
                school=self.school,
                day="Monday",
                start_time=(first + timedelta(minutes=45 * index)).time(),
                end_time=(first + timedelta(minutes=45 * (index + 1))).time(),
            )
        self.client.force_login(self.admin)

    def _save_breaks(self):
        """Give the school a saved daily rhythm, the way the editor does."""
        for kind, start, end in (
                ("tea", "10:00", "10:20"),
                ("large", "12:30", "13:10"),
                ("games", "15:00", "15:30"),
                ("remedial", "16:00", "16:45")):
            TimetableBreak.objects.create(
                school=self.school, kind=kind,
                start_time=time(*map(int, start.split(":"))),
                end_time=time(*map(int, end.split(":"))),
                is_active=True)

    def test_ten_periods_and_all_weekly_breaks_render(self):
        self._save_breaks()
        response = self.client.get(reverse("timetable_grid"))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()

        self.assertIn('data-periods="10"', html)
        self.assertEqual(html.count('<th class="period-head"'), 10)

        for key, label in (
            ("tea", "TEA BREAK"),
            ("large", "LARGE BREAK"),
            ("games", "GAMES BREAK"),
            ("remedial", "REMEDIAL"),
        ):
            self.assertContains(response, label)
            self.assertIn(f'data-break="{key}"', html)
            # A single body cell spans all five weekdays, so the coloured
            # break band runs continuously from Monday to Friday.
            self.assertEqual(html.count(f'class="break-cell break-{key}"'), 1)

        self.assertEqual(html.count('rowspan="5"'), 4)
        self.assertContains(response, "Edit break times")

    def test_breaks_stay_in_reading_order(self):
        self._save_breaks()
        html = self.client.get(reverse("timetable_grid")).content.decode()
        self.assertLess(html.index('data-break="tea"'), html.index('data-break="large"'))
        self.assertLess(html.index('data-break="large"'), html.index('data-break="games"'))
        self.assertLess(html.index('data-break="games"'), html.index('data-break="remedial"'))

    def test_breaks_render_only_after_the_school_saves_them(self):
        """A derived rhythm is not the school's schedule: until the school (or
        its head office) saves break times the grid has no break columns, and
        the editor still offers sensible prefilled times for that first save."""
        response = self.client.get(reverse("timetable_grid"))
        html = response.content.decode()

        self.assertNotIn('data-break="tea"', html)
        self.assertNotIn("TEA BREAK", html)
        self.assertContains(response, "Edit break times")
        self.assertContains(
            response, "No break times are saved for this campus yet")
        # Editor prefill for the first save.
        self.assertIn('name="start_tea"', html)
        self.assertIn('name="active_tea"', html)

    def test_school_admin_can_edit_break_times_and_hide_remedial(self):
        response = self.client.post(reverse("edit_timetable_breaks"), {
            "active_tea": "on",
            "start_tea": "10:05",
            "end_tea": "10:25",
            "active_large": "on",
            "start_large": "12:40",
            "end_large": "13:20",
            "active_games": "on",
            "start_games": "15:10",
            "end_games": "15:40",
            "start_remedial": "16:10",
            "end_remedial": "16:55",
        })
        self.assertEqual(response.status_code, 302)
        self.assertIn("?breaks=saved", response.url)

        tea = TimetableBreak.objects.get(school=self.school, kind="tea")
        self.assertEqual(tea.start_time.strftime("%H:%M"), "10:05")
        self.assertEqual(tea.end_time.strftime("%H:%M"), "10:25")
        self.assertTrue(tea.is_active)
        self.assertFalse(
            TimetableBreak.objects.get(school=self.school, kind="remedial").is_active
        )

        html = self.client.get(reverse("timetable_grid")).content.decode()
        self.assertIn("10:05", html)
        self.assertIn('data-break="tea"', html)
        self.assertNotIn('data-break="remedial"', html)

    def test_invalid_break_times_are_rejected(self):
        response = self.client.post(reverse("edit_timetable_breaks"), {
            "active_tea": "on",
            "start_tea": "10:30",
            "end_tea": "10:00",
            "active_large": "on",
            "start_large": "12:40",
            "end_large": "13:20",
            "active_games": "on",
            "start_games": "15:10",
            "end_games": "15:40",
            "start_remedial": "16:10",
            "end_remedial": "16:55",
        })
        self.assertEqual(response.status_code, 302)
        self.assertFalse(TimetableBreak.objects.filter(school=self.school).exists())

    def test_teacher_cannot_edit_break_times(self):
        teacher = User.objects.create_user(
            username="tt_teacher", password="pass12345",
            role="teacher", school=self.school,
        )
        self.client.force_login(teacher)
        response = self.client.post(reverse("edit_timetable_breaks"), {
            "active_tea": "on",
            "start_tea": "10:05",
            "end_tea": "10:25",
        })
        self.assertEqual(response.status_code, 302)
        self.assertFalse(TimetableBreak.objects.filter(school=self.school).exists())


def pdf_text(content):
    reader = PdfReader(BytesIO(content))
    return " ".join(
        " ".join((page.extract_text() or "").split())
        for page in reader.pages
    )


class TimetableDownloadTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Download Academy", code="TTD01")
        self.admin = User.objects.create_user(
            username="tt_download_admin", password="pass12345",
            role="admin", school=self.school,
        )
        stream = Stream.objects.create(school=self.school, name="East")
        self.class_a = SchoolClass.objects.create(
            school=self.school, name="Grade 9A", stream=stream,
        )
        self.class_b = SchoolClass.objects.create(
            school=self.school, name="Grade 9B", stream=stream,
        )
        self.subject_a = Subject.objects.create(school=self.school, name="Mathematics A")
        self.subject_b = Subject.objects.create(school=self.school, name="Physics B")
        self.teacher_a = Teacher.objects.create(school=self.school, full_name="Teacher Alpha")
        self.teacher_b = Teacher.objects.create(school=self.school, full_name="Teacher Beta")
        self.slot = TimeSlot.objects.create(
            school=self.school, day="Monday",
            start_time=time(8, 0), end_time=time(8, 40),
        )
        Timetable.objects.create(
            school=self.school, class_obj=self.class_a, stream=stream,
            subject=self.subject_a, teacher=self.teacher_a, timeslot=self.slot,
        )
        Timetable.objects.create(
            school=self.school, class_obj=self.class_b, stream=stream,
            subject=self.subject_b, teacher=self.teacher_b, timeslot=self.slot,
        )
        # The downloads show the breaks the school saved, so save all four.
        for kind, start, end in (
                ("tea", time(9, 30), time(9, 50)),
                ("large", time(11, 0), time(11, 30)),
                ("games", time(13, 0), time(13, 30)),
                ("remedial", time(16, 0), time(16, 45))):
            TimetableBreak.objects.create(
                school=self.school, kind=kind,
                start_time=start, end_time=end,
            )
        self.client.force_login(self.admin)

    def test_master_pdf_contains_every_lesson_in_a_shared_slot_and_breaks(self):
        response = self.client.get(reverse("download_master_timetable"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")

        text = pdf_text(response.content)
        for expected in (
            "Mathematics A", "Physics B",
            "Teacher Alpha", "Teacher Beta",
            "TEA BREAK", "LARGE BREAK", "GAMES BREAK", "REMEDIAL",
        ):
            self.assertIn(expected, text)

    def test_teacher_pdf_contains_their_lessons_and_breaks_only(self):
        response = self.client.get(
            reverse("download_teacher_timetable"),
            {"teacher": self.teacher_a.id},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")

        text = pdf_text(response.content)
        self.assertIn("Mathematics A", text)
        self.assertIn("TEA BREAK", text)
        self.assertNotIn("Physics B", text)


class TimetableExportFormatTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Export Academy", code="TTE01")
        self.admin = User.objects.create_user(
            username="tt_export_admin", password="pass12345",
            role="admin", school=self.school,
        )
        stream = Stream.objects.create(school=self.school, name="North")
        self.class_a = SchoolClass.objects.create(
            school=self.school, name="Grade 8A", stream=stream,
        )
        self.class_b = SchoolClass.objects.create(
            school=self.school, name="Grade 8B", stream=stream,
        )
        self.slot = TimeSlot.objects.create(
            school=self.school, day="Monday",
            start_time=time(8, 0), end_time=time(8, 40),
        )
        Timetable.objects.create(
            school=self.school, class_obj=self.class_a, stream=stream,
            subject=Subject.objects.create(school=self.school, name="Biology A"),
            teacher=Teacher.objects.create(school=self.school, full_name="Teacher A"),
            timeslot=self.slot,
        )
        Timetable.objects.create(
            school=self.school, class_obj=self.class_b, stream=stream,
            subject=Subject.objects.create(school=self.school, name="Chemistry B"),
            teacher=Teacher.objects.create(school=self.school, full_name="Teacher B"),
            timeslot=self.slot,
        )
        self.client.force_login(self.admin)

    def test_class_timetable_pdf_only_contains_that_class(self):
        response = self.client.get(
            reverse("download_class_timetable"), {"class": self.class_a.id})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        text = pdf_text(response.content)
        self.assertIn("Biology A", text)
        self.assertIn("Grade 8A", text)
        self.assertNotIn("Chemistry B", text)

    def test_class_timetable_word_export(self):
        from docx import Document

        response = self.client.get(
            reverse("download_class_timetable"),
            {"class": self.class_a.id, "format": "docx"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("wordprocessingml", response["Content-Type"])
        document = Document(BytesIO(response.content))
        text = " ".join(
            cell.text
            for table in document.tables
            for row in table.rows
            for cell in row.cells
        )
        self.assertIn("Biology A", text)
        self.assertNotIn("Chemistry B", text)

    def test_class_timetable_excel_export(self):
        from openpyxl import load_workbook

        response = self.client.get(
            reverse("download_class_timetable"),
            {"class": self.class_a.id, "format": "xlsx"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("spreadsheetml", response["Content-Type"])
        sheet = load_workbook(BytesIO(response.content)).active
        text = " ".join(
            str(value or "")
            for row in sheet.iter_rows(values_only=True)
            for value in row
        )
        self.assertIn("Biology A", text)
        self.assertNotIn("Chemistry B", text)
        # A header a bursar can filter on, not just a picture of the grid.
        headers = [cell for cell in next(
            sheet.iter_rows(min_row=4, max_row=4, values_only=True))]
        self.assertEqual(headers[-1], "Room")
        self.assertIn("Day", headers)

    def test_class_timetable_csv_export(self):
        import csv

        response = self.client.get(
            reverse("download_class_timetable"),
            {"class": self.class_a.id, "format": "csv"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/csv", response["Content-Type"])
        self.assertIn(".csv", response["Content-Disposition"])
        # utf-8-sig so Excel on Windows opens the BOM correctly.
        rows = list(csv.reader(response.content.decode("utf-8-sig").splitlines()))
        self.assertEqual(rows[0], ["Grade 8A — Weekly Timetable"])
        self.assertEqual(
            rows[3],
            ["Day", "Start", "End", "Class", "Stream", "Subject",
             "Teacher", "Room"],
        )
        self.assertEqual(rows[4][:3], ["Monday", "08:00", "08:40"])
        self.assertIn("Biology A", rows[4])
        self.assertNotIn("Chemistry B", response.content.decode("utf-8-sig"))

    def test_teacher_csv_drops_the_teacher_column(self):
        import csv

        teacher = Teacher.objects.get(full_name="Teacher A")
        response = self.client.get(
            reverse("download_teacher_timetable"),
            {"teacher": teacher.id, "format": "csv"},
        )
        rows = list(csv.reader(response.content.decode("utf-8-sig").splitlines()))
        self.assertNotIn("Teacher", rows[3])

    def test_master_and_teacher_support_word(self):
        master = self.client.get(
            reverse("download_master_timetable"), {"format": "word"})
        self.assertIn("wordprocessingml", master["Content-Type"])

        teacher = Teacher.objects.get(full_name="Teacher A")
        response = self.client.get(
            reverse("download_teacher_timetable"),
            {"teacher": teacher.id, "format": "docx"},
        )
        self.assertIn("wordprocessingml", response["Content-Type"])

    def test_master_pdf_handles_more_than_twelve_lessons_in_one_slot(self):
        busy_stream = Stream.objects.get(school=self.school, name="North")
        for index in range(30):
            extra_class = SchoolClass.objects.create(
                school=self.school, name=f"Extra {index:02d}",
                stream=busy_stream,
            )
            Timetable.objects.create(
                school=self.school, class_obj=extra_class, stream=busy_stream,
                subject=Subject.objects.create(
                    school=self.school, name=f"Subject {index:02d}"),
                teacher=Teacher.objects.create(
                    school=self.school, full_name=f"Teacher {index:02d}"),
                timeslot=self.slot,
            )
        response = self.client.get(reverse("download_master_timetable"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        text = pdf_text(response.content)
        self.assertIn("Subject 29", text)


class TimeSlotPagesTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Slots Academy", code="TTS01")
        self.admin = User.objects.create_user(
            username="tt_slot_admin", password="pass12345",
            role="admin", school=self.school,
        )
        self.client.force_login(self.admin)

    def test_list_shows_weekday_and_slot_actions(self):
        slot = TimeSlot.objects.create(
            school=self.school, day="Wednesday",
            start_time=time(9, 0), end_time=time(9, 40),
        )
        response = self.client.get(reverse("timeslot_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Wednesday")
        self.assertContains(response, reverse("edit_timeslot", args=[slot.id]))
        self.assertContains(response, reverse("delete_timeslot", args=[slot.id]))
        self.assertContains(response, "Free")

    def test_add_and_edit_slot(self):
        response = self.client.post(reverse("add_timeslot"), {
            "day": "Tuesday", "start_time": "08:00", "end_time": "08:40",
        })
        self.assertEqual(response.status_code, 302)
        slot = TimeSlot.objects.get(school=self.school, day="Tuesday")
        response = self.client.post(reverse("edit_timeslot", args=[slot.id]), {
            "day": "Tuesday", "start_time": "08:10", "end_time": "08:50",
        })
        self.assertEqual(response.status_code, 302)
        slot.refresh_from_db()
        self.assertEqual(slot.start_time.strftime("%H:%M"), "08:10")

    def test_used_slot_cannot_be_deleted(self):
        slot = TimeSlot.objects.create(
            school=self.school, day="Thursday",
            start_time=time(10, 0), end_time=time(10, 40),
        )
        stream = Stream.objects.create(school=self.school, name="West")
        class_obj = SchoolClass.objects.create(
            school=self.school, name="Grade 7", stream=stream)
        Timetable.objects.create(
            school=self.school, class_obj=class_obj, stream=stream,
            subject=Subject.objects.create(school=self.school, name="History"),
            teacher=Teacher.objects.create(school=self.school, full_name="Teacher H"),
            timeslot=slot,
        )
        response = self.client.post(reverse("delete_timeslot", args=[slot.id]))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(TimeSlot.objects.filter(pk=slot.id).exists())
