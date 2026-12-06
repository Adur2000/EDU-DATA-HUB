"""Who is in school — the one dining headcount the kitchen and store share.

The kitchen forecast and the requisition quantities used to be driven by the
numbers somebody typed into the menu plan, so boarders and staff stayed at 0
until a chef retyped them, while day scholars came from the live register. This
module answers the question from the school's own data instead:

* **Boarders** — ``Student.student_type`` "Boarding" / "Weekly Boarding".
* **Day scholars** — every other student.
* **Attendance overlay** — once a register is marked for a group that day, the
  present count wins; before it is marked, the enrolled count is used so a
  lunch never forecasts zero because nobody has signed in yet.
* **Teachers** — today's teacher-attendance "Present" rows when they exist,
  otherwise the teacher roster.
* **Support staff** — the staff register, excluding the teacher rows that
  mirror ``Teacher`` (so nobody is counted twice).

Every figure is per school; nothing here reads another tenant's rows.
"""
from django.db.models import Count

from results.models import Attendance, StaffRecord, Student, Teacher, TeacherAttendance

#: ``Student.student_type`` values that sleep at school.
BOARDING_TYPES = ("Boarding", "Weekly Boarding")


def _present_split(school, day):
    """(boarders present, day scholars present, boarders marked, day marked)."""
    rows = (Attendance.objects
            .filter(student__school=school, date=day, status="Present")
            .values("student__student_type")
            .annotate(count=Count("id")))
    present_boarders = present_day = 0
    for row in rows:
        if row["student__student_type"] in BOARDING_TYPES:
            present_boarders += row["count"]
        else:
            present_day += row["count"]
    boarders_marked = Attendance.objects.filter(
        student__school=school, date=day,
        student__student_type__in=BOARDING_TYPES).exists()
    day_marked = Attendance.objects.filter(
        student__school=school, date=day).exclude(
            student__student_type__in=BOARDING_TYPES).exists()
    return present_boarders, present_day, boarders_marked, day_marked


def dining_headcount(school, day):
    """The people who eat at this school on ``day``.

    Returns a dict with ``boarders``, ``day_scholars``, ``students``,
    ``teachers``, ``support_staff``, ``staff`` and ``total`` plus the flags
    that explain which figures came from a register.
    """
    if school is None:
        return {
            "day": day, "boarders": 0, "day_scholars": 0, "students": 0,
            "teachers": 0, "support_staff": 0, "staff": 0, "total": 0,
            "boarders_from_register": False,
            "day_scholars_from_register": False,
            "teachers_from_register": False,
        }

    enrolled_boarders = Student.objects.filter(
        school=school, student_type__in=BOARDING_TYPES).count()
    enrolled_day = Student.objects.filter(school=school).exclude(
        student_type__in=BOARDING_TYPES).count()

    present_boarders, present_day, boarders_marked, day_marked = _present_split(
        school, day)

    boarders = present_boarders if boarders_marked else enrolled_boarders
    day_scholars = present_day if day_marked else enrolled_day

    # Teachers: the teacher-attendance desk is the live signal ("teachers
    # logged in"); before anyone is marked, the roster is the honest estimate.
    attendance_rows = TeacherAttendance.objects.filter(
        date=day, teacher__school=school)
    teachers_from_register = attendance_rows.exists()
    if teachers_from_register:
        teachers = (attendance_rows.filter(status="Present")
                    .values("teacher_id").distinct().count())
    else:
        teachers = Teacher.objects.filter(school=school).count()

    # StaffRecord holds one row per teacher too (role "Teacher"); excluding
    # those keeps the support count additive with the teacher count.
    support_staff = (StaffRecord.objects.filter(school=school)
                     .exclude(role="Teacher").count())

    students = boarders + day_scholars
    staff = teachers + support_staff
    return {
        "day": day,
        "boarders": boarders,
        "day_scholars": day_scholars,
        "students": students,
        "teachers": teachers,
        "support_staff": support_staff,
        "staff": staff,
        "total": students + staff,
        "enrolled_boarders": enrolled_boarders,
        "enrolled_day_scholars": enrolled_day,
        "boarders_from_register": boarders_marked,
        "day_scholars_from_register": day_marked,
        "teachers_from_register": teachers_from_register,
    }
