"""
Demo-mode data seeding (idempotent).

Creates a "Sunrise Academy (Demo)" school, a `demo` admin account, and rich,
realistic data across every module so a visitor can explore the whole system
with nothing blank.

Run once:   python manage.py shell -c "from results.demo_seed import ensure_demo_data; ensure_demo_data()"
Or lazily:  the demo-login view calls ensure_demo_data() on first use.
"""
import random
from datetime import date, timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from .models import (
    School, User, Student, Teacher, Stream, SchoolClass, AcademicYear, Term,
    Subject, Exam, Result, Attendance, SchoolSubscription, Invoice, Fee,
)

DEMO_SCHOOL_CODE = "DEMO01"
DEMO_USERNAME = "demo"
DEMO_PASSWORD = "demo123"

# ---------------------------------------------------------------------------
# Data pools
# ---------------------------------------------------------------------------

FIRST_NAMES = [
    "Brian", "Grace", "Peter", "Faith", "Kevin", "Mercy", "Ian", "Lucy",
    "Evans", "Carol", "Dennis", "Sharon", "Alex", "Diana", "Samuel", "Esther",
    "Edwin", "Nyambura", "John", "Cynthia", "Felix", "Janet", "Victor", "Sylvia",
]
LAST_NAMES = [
    "Otieno", "Wanjiru", "Kamau", "Achieng", "Mwangi", "Atieno", "Njoroge", "Chebet",
    "Odhiambo", "Njeri", "Mutua", "Wafula", "Kimani", "Akinyi", "Ochieng", "Muthoni",
    "Kipchoge", "Faith", "Waweru", "Jeruto", "Barasa", "Chepkemoi", "Mwenda", "Auma",
]
GENDERS = ["Male", "Female", "Male", "Female", "Male", "Female", "Male", "Female"] * 3

SUBJECTS = [
    ("English", "ENG"), ("Kiswahili", "KIS"), ("Mathematics", "MAT"),
    ("Integrated Science", "SCI"), ("Pre-Technical Studies", "PRE"),
    ("CRE", "CRE"), ("Social Studies", "SST"), ("Agriculture", "AGR"),
]

TEACHERS = [
    ("Mr. Daniel Otieno", "daniel.otieno@sunrise.demo"),
    ("Mrs. Grace Wanjiru", "grace.wanjiru@sunrise.demo"),
    ("Mr. Peter Kamau", "peter.kamau@sunrise.demo"),
    ("Ms. Faith Achieng", "faith.achieng@sunrise.demo"),
    ("Mr. Kevin Mwangi", "kevin.mwangi@sunrise.demo"),
    ("Mrs. Mercy Atieno", "mercy.atieno@sunrise.demo"),
    ("Mr. Ian Njoroge", "ian.njoroge@sunrise.demo"),
    ("Ms. Lucy Chebet", "lucy.chebet@sunrise.demo"),
]


def _mark(i, j, offset):
    """Deterministic, realistic exam mark between 38 and 96."""
    return 38 + (i * 7 + j * 5 + offset * 11) % 59


# ---------------------------------------------------------------------------
# Main entry
# ---------------------------------------------------------------------------

def _demo_seed_complete(school, user):
    """True when a previous run already seeded every module.

    The ``Welcome to Demo Mode`` notification is written by the last section of
    the seed, so its presence (next to the demo user and some students) proves
    the full pass finished. Without this check every visit to Demo mode re-ran
    the whole ~80-lookup ``get_or_create`` walk before redirecting, which is a
    noticeable pause once the demo school already exists on a hosted database.
    A partial or older seed simply runs the idempotent pass again.
    """
    if user is None:
        return False
    from modules.communication.models import Notification

    return (
        Notification.objects.filter(
            school=school, user=user, title="Welcome to Demo Mode").exists()
        and Student.objects.filter(school=school).exists()
    )


@transaction.atomic
def ensure_demo_data():
    """Create (or return) the demo school, demo user and full demo dataset."""
    school = School.objects.filter(code=DEMO_SCHOOL_CODE).first()

    if school is None:
        school = _create_school()
    user = User.objects.filter(username=DEMO_USERNAME, school=school).first()
    if user is None:
        user = _create_demo_user(school)

    # Fast path: the demo dataset is already complete, so skip the idempotent
    # rebuild (see _demo_seed_complete).
    if _demo_seed_complete(school, user):
        return user, school

    if not SchoolSubscription.objects.filter(school=school).exists():
        SchoolSubscription.objects.create(
            school=school, plan_type="paid", start_date=date.today(),
            end_date=date.today() + timedelta(days=365), is_active=True,
        )

    # ----- academics ------------------------------------------------------
    year = AcademicYear.objects.filter(school=school, name="2026").first()
    if year is None:
        year = AcademicYear.objects.create(
            school=school, name="2026",
            start_date=date(2026, 1, 6), end_date=date(2026, 11, 27), is_current=True,
        )
    terms = {}
    for i, (name, sd, ed) in enumerate(
        [("Term 1", date(2026, 1, 6), date(2026, 4, 10)),
         ("Term 2", date(2026, 5, 4), date(2026, 8, 7)),
         ("Term 3", date(2026, 9, 7), date(2026, 11, 27))], start=1
    ):
        terms[name] = Term.objects.get_or_create(
            school=school, academic_year=year, name=name,
            defaults={"start_date": sd, "end_date": ed},
        )[0]

    streams = {}
    for sname in ["Sciences", "Humanities", "Business"]:
        streams[sname] = Stream.objects.get_or_create(school=school, name=sname)[0]

    classes = {}
    class_specs = [
        ("Form 1A", streams["Sciences"]), ("Form 1B", streams["Humanities"]),
        ("Form 2A", streams["Sciences"]), ("Form 3A", streams["Business"]),
    ]
    for cname, stream in class_specs:
        classes[cname] = SchoolClass.objects.get_or_create(
            name=cname, stream=stream, school=school)[0]

    subjects = {}
    for sname, scode in SUBJECTS:
        subjects[sname] = Subject.objects.get_or_create(
            school=school, name=sname, defaults={"code": scode})[0]

    teachers = {}
    for tname, temail in TEACHERS:
        t = Teacher.objects.filter(school=school, email=temail).first()
        if t is None:
            t = Teacher.objects.create(school=school, full_name=tname, email=temail)
        teachers[tname] = t
    # Assign class teachers
    class_teachers = [teachers["Mr. Daniel Otieno"], teachers["Mrs. Grace Wanjiru"],
                      teachers["Mr. Peter Kamau"], teachers["Mrs. Mercy Atieno"]]
    for cls, ct in zip(classes.values(), class_teachers):
        if not cls.teacher:
            cls.teacher = ct
            cls.save()

    # ----- students -------------------------------------------------------
    students = []
    if not Student.objects.filter(school=school).exists():
        cls_names = list(classes.keys())
        rng = random.Random(2026)
        for idx in range(24):
            cname = cls_names[idx % 4]
            full = f"{FIRST_NAMES[idx]} {LAST_NAMES[idx]}"
            dob = date(2010 + (idx % 3), 1 + (idx % 12), 1 + (idx % 27))
            students.append(Student.objects.create(
                school=school,
                student_id=f"SA/2026/{idx + 1:04d}",
                name=full,
                gender=GENDERS[idx],
                date_of_birth=dob,
                student_class=classes[cname],
                parent_name=f"Mr./Mrs. {LAST_NAMES[idx]}",
                parent_phone=f"+2547{rng.randint(10000000, 99999999)}",
                prefect_of_class=(idx % 8 == 0),
            ))
    else:
        students = list(Student.objects.filter(school=school))

    # ----- exams + results -------------------------------------------------
    exam_defs = [
        ("End Term 1 Exam", terms["Term 1"]),
        ("End Term 2 Exam", terms["Term 2"]),
    ]
    exams = {}
    for ename, term in exam_defs:
        exams[ename] = Exam.objects.get_or_create(
            name=ename, year=2026, term=term, school=school,
            defaults={"max_score": 100, "is_active": True},
        )[0]

    if not Result.objects.filter(school=school).exists():
        subj_list = list(subjects.values())
        for si, student in enumerate(students):
            for offset, exam in enumerate(exams.values()):
                for ji, subject in enumerate(subj_list):
                    Result.objects.create(
                        student=student, subject=subject, exam=exam,
                        exam_date=exam.term.end_date, marks=float(_mark(si, ji, offset)),
                        submitted_by=user, school=school, is_submitted=True,
                    )

    # ----- attendance (recent week, explicit dates) -------------------------
    if not Attendance.objects.filter(student__school=school).exists():
        for offset in range(5):
            day = timezone.localdate() - timedelta(days=offset)
            for student in students[:12]:
                Attendance.objects.create(
                    student=student, date=day,
                    status="Present", updated_by=user,
                )

    # ----- invoices + fee payments (accounting / tuition) ------------------
    if not Invoice.objects.filter(school=school).exists():
        for i, student in enumerate(students[:8]):
            term_name = f"Term {(i % 3) + 1}"
            inv = Invoice.objects.create(
                school=school, student=student, term=term_name,
                invoice_number=f"INV-2026-{i + 1:04d}",
                tuition=Decimal("45000.00"), transport=Decimal("8000.00"),
                other_fees=Decimal("5000.00"), due_date=date(2026, 2, 28),
            )
            if i % 4 != 3:  # everyone except every 4th has paid something
                Fee.objects.create(
                    school=school, student=student, invoice=inv,
                    amount=Decimal("30000.00") if i % 2 == 0 else Decimal("58000.00"),
                    term=term_name, category="Fee", payment_method="M-Pesa",
                    transaction_code=f"MPR{i}2026", received_by=user,
                )

    # ----- transport -------------------------------------------------------
    from modules.transport.models import (
        Vehicle, Driver, TransportRoute, RouteStop, StudentBusAssignment,
        BoardingRecord, MaintenanceRecord, FuelRecord, SafetyChecklist,
        IncidentReport, VehicleLocation, TransportAnnouncement,
    )
    if not Vehicle.objects.filter(school=school).exists():
        v1 = Vehicle.objects.create(school=school, registration_number="KDD 123A",
                                    make="Toyota", model="Coaster", year=2020, color="White",
                                    capacity=30, fuel_type="diesel", status="active",
                                    insurance_expiry=date(2026, 12, 31),
                                    ntsa_inspection_expiry=date(2026, 10, 15))
        v2 = Vehicle.objects.create(school=school, registration_number="KDA 456B",
                                    make="Nissan", model="Civilian", year=2019, color="Blue",
                                    capacity=30, fuel_type="diesel", status="active",
                                    insurance_expiry=date(2026, 11, 30),
                                    ntsa_inspection_expiry=date(2026, 9, 20))
        v3 = Vehicle.objects.create(school=school, registration_number="KBX 789C",
                                    make="Mercedes", model="Sprinter", year=2021, color="Silver",
                                    capacity=26, fuel_type="diesel", status="maintenance",
                                    insurance_expiry=date(2026, 8, 15),
                                    ntsa_inspection_expiry=date(2026, 8, 1))
        v4 = Vehicle.objects.create(school=school, registration_number="KCB 101D",
                                    make="Toyota", model="Hiace", year=2022, color="White",
                                    capacity=14, fuel_type="diesel", status="active",
                                    insurance_expiry=date(2027, 1, 15),
                                    ntsa_inspection_expiry=date(2026, 12, 1))
        vehicles = [v1, v2, v3, v4]

        d1 = Driver.objects.create(school=school, name="James Mwangi", license_number="DL-88421",
                                   license_expiry=date(2027, 5, 1), contact="+254722111222",
                                   assigned_vehicle=v1)
        d2 = Driver.objects.create(school=school, name="Samuel Otieno", license_number="DL-77134",
                                   license_expiry=date(2026, 12, 1), contact="+254733222333",
                                   assigned_vehicle=v2)
        d3 = Driver.objects.create(school=school, name="David Kimani", license_number="DL-66257",
                                   license_expiry=date(2027, 3, 15), contact="+254744333444",
                                   assigned_vehicle=v3)
        d4 = Driver.objects.create(school=school, name="Peter Njoroge", license_number="DL-55930",
                                   license_expiry=date(2026, 10, 20), contact="+254755444555",
                                   assigned_vehicle=v4)

        r1 = TransportRoute.objects.create(school=school, route_name="Westlands Route",
                                           start_location="School Gate", end_location="Westlands",
                                           distance_km=12.5, estimated_time_minutes=35)
        r2 = TransportRoute.objects.create(school=school, route_name="Karen Route",
                                           start_location="School Gate", end_location="Karen",
                                           distance_km=18.0, estimated_time_minutes=50)
        r3 = TransportRoute.objects.create(school=school, route_name="Rongai Route",
                                           start_location="School Gate", end_location="Rongai",
                                           distance_km=22.0, estimated_time_minutes=60)
        routes = [r1, r2, r3]

        stops_spec = [
            (r1, "Westlands Roundabout", 1, -1.267000, 36.810000, "06:40", "17:00"),
            (r1, "Parklands", 2, -1.261000, 36.815000, "06:50", "16:50"),
            (r1, "Hurlingham", 3, -1.288000, 36.798000, "07:00", "16:40"),
            (r2, "Karen Hardy", 1, -1.319000, 36.724000, "06:30", "17:10"),
            (r2, "Langata", 2, -1.354000, 36.746000, "06:45", "16:55"),
            (r3, "Rongai Town", 1, -1.388000, 36.764000, "06:20", "17:20"),
        ]
        stops = []
        for r, sname, order, lat, lng, am, pm in stops_spec:
            stops.append(RouteStop.objects.create(
                route=r, stop_name=sname, stop_order=order, latitude=lat, longitude=lng,
                morning_pickup=am, evening_dropoff=pm,
            ))
        for r, v in ((r1, v1), (r2, v2), (r3, v4)):
            r.vehicles.add(v)  # sets Vehicle.assigned_route via reverse FK

        for i, student in enumerate(students[:6]):
            StudentBusAssignment.objects.create(
                school=school, student=student, vehicle=[v1, v1, v2, v2, v4, v4][i],
                route=[r1, r1, r2, r2, r3, r3][i], stop=stops[i], seat_number=f"{i + 1}A",
                academic_year=year, is_active=True,
            )

        loc_spec = [
            (v1, -1.278500, 36.808100, 42.0, 90.0),
            (v2, -1.294000, 36.822000, 28.0, 220.0),
            (v4, -1.310000, 36.790000, 55.0, 135.0),
        ]
        for v, lat, lng, spd, hdg in loc_spec:
            VehicleLocation.objects.create(
                vehicle=v, latitude=lat, longitude=lng, speed_kmh=spd, heading=hdg,
                is_active=True, timestamp=timezone.now(),
            )

        BoardingRecord.objects.create(school=school, student=students[0], vehicle=v1,
                                      morning_boarded=True, morning_alighted=True,
                                      evening_boarded=True, evening_alighted=True,
                                      recorded_by=user)
        BoardingRecord.objects.create(school=school, student=students[1], vehicle=v1,
                                      morning_boarded=True, morning_alighted=True,
                                      evening_boarded=False, evening_alighted=False,
                                      recorded_by=user)

        MaintenanceRecord.objects.create(vehicle=v3, maintenance_type="brake_service",
                                         date=date(2026, 7, 20), cost=Decimal("18500.00"),
                                         provider="AutoCare Kenya", status="in_progress",
                                         created_by=user)
        MaintenanceRecord.objects.create(vehicle=v1, maintenance_type="oil_change",
                                         date=date(2026, 6, 10), cost=Decimal("6500.00"),
                                         provider="AutoCare Kenya", status="completed",
                                         created_by=user)

        FuelRecord.objects.create(vehicle=v1, driver=d1, date=date(2026, 8, 1),
                                  amount_liters=Decimal("80"), cost_per_liter=Decimal("198.50"),
                                  total_cost=Decimal("15880.00"), odometer_reading=Decimal("45210"),
                                  supplier="TotalEnergies")
        FuelRecord.objects.create(vehicle=v2, driver=d2, date=date(2026, 7, 28),
                                  amount_liters=Decimal("75"), cost_per_liter=Decimal("196.00"),
                                  total_cost=Decimal("14700.00"), odometer_reading=Decimal("58900"),
                                  supplier="TotalEnergies")

        SafetyChecklist.objects.create(vehicle=v1, driver=d1, date=date(2026, 8, 4),
                                       tires_ok=True, brakes_ok=True, lights_ok=True, horn_ok=True,
                                       mirrors_ok=True, fuel_level_ok=True,
                                       fire_extinguisher_ok=True, first_aid_ok=True, checked_by=user)
        SafetyChecklist.objects.create(vehicle=v2, driver=d2, date=date(2026, 8, 4),
                                       tires_ok=True, brakes_ok=True, lights_ok=True, horn_ok=True,
                                       mirrors_ok=True, fuel_level_ok=True,
                                       fire_extinguisher_ok=True, first_aid_ok=False, checked_by=user)

        IncidentReport.objects.create(vehicle=v2, driver=d2, date=date(2026, 7, 15),
                                      incident_type="breakdown", location="Langata Rd",
                                      description="Minor radiator leak on the way to school.",
                                      actions_taken="Towed to AutoCare, repaired same day.",
                                      status="resolved", reported_by=user)

        TransportAnnouncement.objects.create(school=school,
                                             title="Route Change — Westlands",
                                             message="Effective Monday, the Westlands bus will pick students 10 minutes earlier due to traffic works on Waiyaki Way.",
                                             created_by=user)

    # ----- library ---------------------------------------------------------
    from modules.library.models import (
        LibraryCategory, LibraryAuthor, LibraryPublisher, Book, BookCopy,
        BookLoan, BookFine, BookReservation, BookReview, LibrarySettings,
    )
    if not LibrarySettings.objects.filter(school=school).exists():
        LibrarySettings.objects.create(school=school)

    cats = {}
    for cname in ["Fiction", "Non-Fiction", "Reference", "Textbook", "Science Fiction"]:
        cats[cname] = LibraryCategory.objects.get_or_create(school=school, name=cname)[0]
    authors = {}
    for aname in ["Chinua Achebe", "Ngugi wa Thiong'o", "George Orwell",
                  "Binyavanga Wainaina", "Chimamanda Ngozi Adichie", "J.K. Rowling"]:
        authors[aname] = LibraryAuthor.objects.get_or_create(school=school, name=aname)[0]
    pubs = {}
    for pname in ["Longhorn Publishers", "Oxford University Press", "East African Educational Publishers",
                  "Penguin Books", "Moran Publishers"]:
        pubs[pname] = LibraryPublisher.objects.get_or_create(school=school, name=pname)[0]

    if not Book.objects.filter(school=school).exists():
        book_spec = [
            ("Things Fall Apart", "9780435900016", "Chinua Achebe", "Penguin Books", 1958, "fiction", "Literature"),
            ("Weep Not, Child", "9780143026240", "Ngugi wa Thiong'o", "Penguin Books", 1964, "fiction", "Literature"),
            ("A Grain of Wheat", "9780439050052", "Ngugi wa Thiong'o", "Longhorn Publishers", 1967, "fiction", "Literature"),
            ("Animal Farm", "9780451526342", "George Orwell", "Penguin Books", 1945, "fiction", "Literature"),
            ("Blossoms of the Savannah", "9789966257497", "Binyavanga Wainaina", "Longhorn Publishers", 2008, "fiction", "Literature"),
            ("Purple Hibiscus", "9780007189887", "Chimamanda Ngozi Adichie", "Penguin Books", 2003, "fiction", "Literature"),
            ("Mathematics Today", "9789966451230", "Chinua Achebe", "Moran Publishers", 2019, "textbook", "Mathematics"),
            ("Integrated Science for Schools", "9780195731111", "Ngugi wa Thiong'o", "Oxford University Press", 2020, "textbook", "Integrated Science"),
            ("Kiswahili Fasaha", "9789966472776", "Chimamanda Ngozi Adichie", "East African Educational Publishers", 2018, "textbook", "Kiswahili"),
            ("Atlas of Kenya", "9789966463920", "George Orwell", "Oxford University Press", 2016, "reference", "Social Studies"),
            ("Encyclopaedia of Science", "9789964704012", "Binyavanga Wainaina", "East African Educational Publishers", 2017, "reference", "Science"),
            ("Harry Potter and the Philosopher's Stone", "9780747532699", "J.K. Rowling", "Penguin Books", 1997, "fiction", "Literature"),
        ]
        for title, isbn, aname, pname, pyear, cat, subj in book_spec:
            book = Book.objects.create(
                school=school, title=title, isbn=isbn, author=authors[aname],
                publisher=pubs[pname], publication_year=pyear, category=cat,
                subject=subj, language="English",
                description=f"Demo catalogue copy of {title} for Sunrise Academy.",
            )
            for c in range(2):
                BookCopy.objects.create(
                    book=book, barcode=f"SA-LIB-{book.pk:04d}-{c + 1}",
                    status="available", section="Main Library", shelf=f"A{book.pk % 9 + 1}",
                    acquired_on=date(2025, 1, 15),
                )
        # one copy under maintenance + one lost to show statuses
        first_copy = BookCopy.objects.filter(status="available").first()
        if first_copy:
            first_copy.status = "under_maintenance"
            first_copy.save()
        second_copy = BookCopy.objects.exclude(pk=first_copy.pk).filter(status="available").first()
        if second_copy:
            second_copy.status = "lost"
            second_copy.save()

        if students:
            # active loans (2 on time, 1 overdue)
            books = list(Book.objects.filter(school=school))
            loan_spec = [
                (books[0], students[0], 6, "borrowed"),
                (books[1], students[1], 9, "borrowed"),
                (books[6], students[2], -4, "borrowed"),  # overdue
            ]
            for book, student, due_in, status in loan_spec:
                copy = book.copies.filter(status="available").first()
                if not copy:
                    continue
                copy.status = "borrowed"
                copy.save()
                loan = BookLoan.objects.create(
                    school=school, copy=copy, student=student, loan_type="student",
                    issued_by=user,
                    borrowed_at=timezone.now() - timedelta(days=abs(due_in) + 10),
                    due_date=date.today() + timedelta(days=due_in),
                    status=status,
                )
                if due_in < 0:
                    BookFine.objects.create(
                        school=school, loan=loan, student=student, reason="late",
                        days_overdue=abs(due_in),
                        amount=Decimal("40.00"), status="unpaid",
                    )
            # a returned loan
            returned_copy = Book.objects.filter(school=school)[2].copies.first()
            if returned_copy:
                BookLoan.objects.create(
                    school=school, copy=returned_copy, student=students[3], loan_type="student",
                    issued_by=user,
                    borrowed_at=timezone.now() - timedelta(days=20),
                    due_date=date.today() - timedelta(days=6), status="returned",
                    returned_at=timezone.now() - timedelta(days=5),
                )
            # a reservation + a couple of reviews
            res_book = Book.objects.filter(school=school)[7]
            BookReservation.objects.create(school=school, book=res_book,
                                           student=students[4], status="waiting")
            BookReview.objects.create(book=books[0], student=students[0], rating=5,
                                      review="A classic — highly recommended for literature class.")
            BookReview.objects.create(book=books[6], student=students[1], rating=4,
                                      review="Very clear worked examples, helped my exam prep.")

    # ----- sports & clubs --------------------------------------------------
    from modules.sports.models import (
        SportTeam, TeamMember, Match, Club, ClubMember, CoCurricularEvent,
        Tournament, EquipmentItem, Facility,
    )
    if not SportTeam.objects.filter(school=school).exists():
        teams_spec = [
            ("Sunrise FC (U16)", "football", "U16", "boys", "Mr. Daniel Otieno"),
            ("Sunrise Eagles (U19)", "basketball", "U19", "mixed", "Mr. Peter Kamau"),
            ("Sunrise Rugby (U14)", "rugby", "U14", "boys", "Mr. Kevin Mwangi"),
            ("Sunrise Athletics", "athletics", "open", "mixed", "Mr. Ian Njoroge"),
        ]
        teams = {}
        for tname, sport, age, gender, coach in teams_spec:
            teams[tname] = SportTeam.objects.create(
                school=school, name=tname, sport=sport, age_group=age, gender=gender,
                coach=teachers[coach], season="2026", description=f"Demo {tname} squad.",
            )
        positions = ["forward", "midfielder", "defender", "goalkeeper"]
        for ti, (tname, _sport, _age, _gender, _coach) in enumerate(teams_spec):
            for si in range(5):
                student = students[(ti * 5 + si) % len(students)]
                TeamMember.objects.get_or_create(
                    team=teams[tname], student=student,
                    defaults={
                        "position": "captain" if si == 0 else positions[si % 4],
                        "jersey_number": si + 1,
                        "height_cm": Decimal("170.0") + si,
                        "weight_kg": Decimal("62.0") + si,
                        "is_captain": si == 0,
                        "status": "active",
                    },
                )
        fc = teams["Sunrise FC (U16)"]
        eagles = teams["Sunrise Eagles (U19)"]
        rug = teams["Sunrise Rugby (U14)"]
        Match.objects.create(school=school, team=fc, opponent="Rovers Academy",
                             date=date(2026, 7, 18), time="15:00", venue="Sunrise Field",
                             match_type="league", status="completed", home_score=3, away_score=1)
        Match.objects.create(school=school, team=fc, opponent="Kings High",
                             date=date(2026, 7, 25), time="16:00", venue="Kings High",
                             match_type="league", status="completed", home_score=1, away_score=2)
        Match.objects.create(school=school, team=eagles, opponent="Valley College",
                             date=date(2026, 8, 15), time="15:30", venue="Sunrise Court",
                             match_type="friendly", status="scheduled")
        Match.objects.create(school=school, team=rug, opponent="Springs School",
                             date=date(2026, 8, 22), time="14:00", venue="Springs Ground",
                             match_type="friendly", status="scheduled")

        clubs_spec = [
            ("Debate Club", "academic", "Debate", "Mr. Daniel Otieno", "Wednesday", "15:00", "Hall B"),
            ("Music Club", "arts", "Music", "Mrs. Grace Wanjiru", "Thursday", "15:00", "Music Room"),
            ("Environmental Club", "social", "Environmental", "Mr. Ian Njoroge", "Friday", "14:00", "Lab 2"),
        ]
        clubs = {}
        for cname, ctype, cat, patron, day, tm, venue in clubs_spec:
            clubs[cname] = Club.objects.get_or_create(
                school=school, name=cname,
                defaults={"club_type": ctype, "category": cat, "patron_teacher": teachers[patron],
                          "meeting_day": day, "meeting_time": tm, "meeting_venue": venue,
                          "capacity": 30, "description": f"Demo {cname}."},
            )[0]
        for ci, club in enumerate(clubs.values()):
            for si in range(6):
                student = students[(ci * 6 + si) % len(students)]
                ClubMember.objects.get_or_create(
                    club=club, student=student,
                    defaults={"role": "leader" if si == 0 else "member", "status": "active"},
                )

        CoCurricularEvent.objects.get_or_create(
            school=school, title="Term 2 Half-Term Holiday",
            defaults={"description": "Mid-term break for all students.",
                      "category": "holiday", "start_date": date(2026, 8, 10),
                      "end_date": date(2026, 8, 14), "venue": "—", "rsvp_enabled": False},
        )
        CoCurricularEvent.objects.get_or_create(
            school=school, title="Inter-House Athletics Trials",
            defaults={"description": "Trials to pick the school athletics team.",
                      "category": "sports", "start_date": date(2026, 8, 18),
                      "end_date": date(2026, 8, 18), "venue": "Sunrise Field",
                      "team": teams["Sunrise Athletics"], "rsvp_enabled": True},
        )
        CoCurricularEvent.objects.get_or_create(
            school=school, title="Debate Championship Finals",
            defaults={"description": "Grand finals of the inter-class debate championship.",
                      "category": "clubs", "start_date": date(2026, 8, 25),
                      "end_date": date(2026, 8, 25), "venue": "Hall A",
                      "club": clubs["Debate Club"], "rsvp_enabled": True},
        )

        tourney, _ = Tournament.objects.get_or_create(
            school=school, name="Sunrise Sports Fest 2026",
            defaults={"sport": "football", "format": "knockout",
                      "start_date": date(2026, 9, 1), "end_date": date(2026, 9, 20),
                      "status": "active"},
        )
        if tourney.teams.count() == 0:
            tourney.teams.add(fc, eagles)

        for ename, ecat, qty in [("Football (size 5)", "ball", 20), ("Match Jerseys", "jersey", 30),
                                 ("Training Cones", "cones", 40), ("First Aid Kit", "equipment", 4)]:
            EquipmentItem.objects.get_or_create(
                school=school, name=ename,
                defaults={"category": ecat, "quantity": qty, "condition": "good"},
            )
        for fname, ftype, cap, fstatus in [("Main Sports Field", "field", 2000, "available"),
                                           ("Basketball Court", "court", 500, "available"),
                                           ("Assembly Hall", "hall", 800, "available"),
                                           ("Swimming Pool", "pool", 300, "maintenance")]:
            Facility.objects.get_or_create(
                school=school, name=fname,
                defaults={"facility_type": ftype, "capacity": cap, "status": fstatus},
            )

    # ----- alumni ----------------------------------------------------------
    from modules.alumni.models import (
        Alumni, AlumniEducation, AlumniCareer, DonationCampaign, Donation, Pledge,
    )
    if not Alumni.objects.filter(school=school).exists():
        alumni_spec = [
            ("Amani Otieno", 2015, "Form 4A", "Male", "amani.otieno@example.com",
             "+254700111222", "Nairobi, Kenya", "Civil engineer at Kenya Railways.",
             "engineering", "Kenya Railways", "Senior Civil Engineer"),
            ("Wanjiru Kamande", 2016, "Form 4B", "Female", "wanjiru.kamande@example.com",
             "+254700222333", "Nairobi, Kenya", "Medical doctor at Kenyatta National Hospital.",
             "medicine", "Kenyatta National Hospital", "Medical Officer"),
            ("Brian Mwangi", 2017, "Form 4A", "Male", "brian.mwangi@example.com",
             "+254700333444", "Nairobi, Kenya", "Software engineer building fintech products.",
             "technology", "M-Pesa Africa", "Software Engineer"),
            ("Grace Njeri", 2018, "Form 4B", "Female", "grace.njeri@example.com",
             "+254700444555", "Nairobi, Kenya", "Advocate at a top commercial law firm.",
             "law", "Njeri & Associates", "Associate Advocate"),
            ("Kevin Kipchoge", 2019, "Form 4A", "Male", "kevin.kipchoge@example.com",
             "+254700555666", "Kisumu, Kenya", "Banker leading SME lending.",
             "business", "Equity Bank", "Relationship Manager"),
            ("Faith Akinyi", 2020, "Form 4B", "Female", "faith.akinyi@example.com",
             "+254700666777", "Nakuru, Kenya", "Teacher championing CBC implementation.",
             "education", "Sunrise Academy", "Science Teacher"),
        ]
        alumni = []
        for idx, (aname, gy, fclass, gend, aemail, aphone, loc, bio, ind, emp, job) in enumerate(alumni_spec):
            a = Alumni.objects.create(
                school=school, name=aname, former_student_id=f"SA/2015/{idx + 1:04d}",
                graduation_year=gy, former_class=fclass, gender=gend, email=aemail,
                phone=aphone, current_location=loc, bio=bio,
                milestones="Got married in 2024; founded a mentorship circle for students.",
                show_email=True, show_phone=True, show_location=True,
                newsletter_opt_in=True, verification_status="admin", is_featured=(idx < 3),
            )
            alumni.append(a)
            AlumniEducation.objects.create(alumni=a, institution="University of Nairobi",
                                           course="Bachelor of " + {
                                               "engineering": "Engineering", "medicine": "Medicine and Surgery",
                                               "technology": "Computer Science", "law": "Law",
                                               "business": "Commerce", "education": "Education",
                                           }[ind], year_graduated=gy + 4)
            AlumniCareer.objects.create(alumni=a, employer=emp, job_title=job,
                                        industry=ind, start_year=gy + 5, is_current=True,
                                        achievements="Recognised with a professional excellence award.")

        camp1 = DonationCampaign.objects.create(
            school=school, title="New Science Laboratory", purpose="infrastructure",
            description="Build a modern science laboratory with 40 workstations and smart boards.",
            target_amount=Decimal("2500000.00"), deadline=date(2026, 12, 31), is_active=True,
        )
        camp2 = DonationCampaign.objects.create(
            school=school, title="Scholarship Fund 2026", purpose="scholarships",
            description="Sponsor bright but needy students through secondary school.",
            target_amount=Decimal("1000000.00"), deadline=date(2026, 10, 31), is_active=True,
        )
        for a, amt, camp in [(alumni[0], "50000", camp1), (alumni[2], "100000", camp1),
                             (alumni[5], "20000", camp2)]:
            Donation.objects.create(
                school=school, campaign=camp, alumni=a, donor_name=a.name,
                donor_email=a.email, amount=Decimal(amt), donation_type="one_time",
                status="paid", payment_method="M-Pesa", phone="254700111222",
                transaction_code="SGF9K2M3", receipt_number=f"RCP-{amt}",
                thank_you_sent=True, date=timezone.now() - timedelta(days=14),
            )
        Pledge.objects.create(school=school, alumni=alumni[1], donor_name=alumni[1].name,
                              donor_email=alumni[1].email, amount=Decimal("5000.00"),
                              frequency="monthly", purpose="development", status="active")

    # ----- health ----------------------------------------------------------
    from modules.health.models import HealthPassport, ClinicVisit
    if not HealthPassport.objects.filter(school=school).exists():
        for i, student in enumerate(students[:6]):
            HealthPassport.objects.create(
                school=school, student=student, blood_type=["O+", "A+", "B+", "O-", "AB+", "A-"][i],
                emergency_contact_name=f"Mr./Mrs. {LAST_NAMES[i]}",
                emergency_contact_phone=f"+2547{i}0000000", emergency_contact_relationship="Parent",
                general_notes="No known chronic conditions.",
            )
        visits_spec = [
            (students[0], "Headache and mild fever", "38.2", "malaria prophylaxis", "Given paracetamol, advised rest."),
            (students[5], "Sprained ankle during PE", "36.9", "sports injury", "RICE protocol, review in 5 days."),
            (students[9], "Stomach ache after lunch", "37.0", "mild food discomfort", "Observation, sent home with note."),
        ]
        for student, symptoms, temp, diag, treat in visits_spec:
            ClinicVisit.objects.create(
                school=school, student=student, symptoms=symptoms,
                temperature_celsius=Decimal(temp), urgency="non_urgent",
                diagnosis=diag, treatment_given=treat, attending_staff=user,
                parent_notified=True,
                visit_datetime=timezone.now() - timedelta(days=2),
            )

    # ----- ERP (suppliers + purchase orders) -------------------------------
    from modules.erp.models import Supplier, PurchaseOrder
    if not Supplier.objects.filter(school=school).exists():
        sup1 = Supplier.objects.create(school=school, name="Kenya Books & Stationery",
                                       contact_person="Anne Wambui", phone="+254711222333",
                                       email="sales@kbs.co.ke", category="stationery",
                                       tax_id="P051234567K", payment_terms="Net 30")
        sup2 = Supplier.objects.create(school=school, name="FreshFarm Foods",
                                       contact_person="Joseph Nduati", phone="+254722333444",
                                       email="orders@freshfarm.co.ke", category="food",
                                       tax_id="P052345678K", payment_terms="COD")
        sup3 = Supplier.objects.create(school=school, name="TechMart Solutions",
                                       contact_person="Linda Moraa", phone="+254733444555",
                                       email="hello@techmart.co.ke", category="it",
                                       tax_id="P053456789K", payment_terms="Net 15")
        PurchaseOrder.objects.create(school=school, supplier=sup1, status="approved",
                                     order_date=date(2026, 7, 10), expected_delivery=date(2026, 8, 20),
                                     notes="Exercise books and exam stationery for Term 3.",
                                     created_by=user)
        PurchaseOrder.objects.create(school=school, supplier=sup3, status="submitted",
                                     order_date=date(2026, 8, 1), expected_delivery=date(2026, 8, 30),
                                     notes="10 classroom projectors.", created_by=user)

    # ----- communication (notifications) -----------------------------------
    from modules.communication.models import Notification
    if not Notification.objects.filter(school=school).exists():
        for title, body, ntype in [
            ("Welcome to Demo Mode", "You are viewing Sunrise Academy with full sample data across every module.", "success"),
            ("End Term 2 results published", "Form 1A results are now available for review and approval.", "info"),
            ("Fees reminder", "Term 2 fee statements are ready. 3 students still have a balance.", "warning"),
        ]:
            Notification.objects.create(school=school, user=user, title=title, body=body,
                                        notification_type=ntype, action_url="/dashboard/")

    return user, school


def _create_school():
    school = School.objects.create(
        name="Sunrise Academy (Demo)",
        code=DEMO_SCHOOL_CODE,
        address="P.O. Box 4521-00100, Nairobi, Kenya",
        phone="+254 700 123 456",
        email="demo@sunriseacademy.ac.ke",
    )
    SchoolSubscription.objects.update_or_create(
        school=school,
        defaults={"plan_type": "paid", "start_date": date.today(),
                  "end_date": date.today() + timedelta(days=365), "is_active": True},
    )
    return school


def _create_demo_user(school):
    user = User.objects.create_user(
        username=DEMO_USERNAME, email="demo@sunriseacademy.ac.ke",
        password=DEMO_PASSWORD, first_name="Demo", last_name="Admin",
        role="admin",
    )
    user.school = school
    user.save()
    school.admin = user
    school.save(update_fields=["admin"])
    return user
