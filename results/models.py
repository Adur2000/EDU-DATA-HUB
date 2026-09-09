        ("other",         "Other"),
    ]
    STATUS_CHOICES = [
        ("available",         "Available"),
        ("assigned",          "Assigned"),
        ("under_maintenance", "Under Maintenance"),
        ("retired",           "Retired"),
    ]

    school        = models.ForeignKey("School", on_delete=models.CASCADE, related_name="assets")
    asset_id      = models.CharField(max_length=50, help_text="Unique asset tag / ID")
    name          = models.CharField(max_length=200)
    category      = models.CharField(max_length=50, choices=CATEGORY_CHOICES)
    serial_number = models.CharField(max_length=100, blank=True, null=True)
    purchase_date = models.DateField(null=True, blank=True)
    purchase_cost = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    current_value = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    location      = models.CharField(max_length=200, blank=True, null=True)
    status        = models.CharField(max_length=30, choices=STATUS_CHOICES, default="available")
    description   = models.TextField(blank=True, null=True)
    created_at    = models.DateTimeField(default=timezone.now)
    updated_at    = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("school", "asset_id")
        ordering = ["category", "name"]

    def __str__(self):
        return f"{self.asset_id} – {self.name}"

    def depreciation_per_year(self, useful_life=5):
        """Straight-line depreciation"""
        if useful_life > 0 and self.purchase_cost > 0:
            return float(self.purchase_cost - self.current_value) / useful_life
        return 0


class AssetAssignment(models.Model):
    asset                = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="assignments")
    assigned_to_user     = models.ForeignKey("User", on_delete=models.SET_NULL,
                                             null=True, blank=True, related_name="asset_assignments")
    assigned_to_name     = models.CharField(max_length=200)
    classroom            = models.ForeignKey("SchoolClass", on_delete=models.SET_NULL,
                                             null=True, blank=True)
    date_assigned        = models.DateField()
    expected_return_date = models.DateField(null=True, blank=True)
    returned_date        = models.DateField(null=True, blank=True)
    notes                = models.TextField(blank=True, null=True)
    created_at           = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f"{self.asset.name} → {self.assigned_to_name}"

    @property
    def is_overdue(self):
        if self.expected_return_date and not self.returned_date:
            import datetime
            return self.expected_return_date < datetime.date.today()
        return False

    @property
    def is_active(self):
        return self.returned_date is None


class MaintenanceSchedule(models.Model):
    STATUS_CHOICES = [
        ("scheduled",   "Scheduled"),
        ("in_progress", "In Progress"),
        ("completed",   "Completed"),
        ("overdue",     "Overdue"),
    ]

    asset            = models.ForeignKey(Asset, on_delete=models.CASCADE,
                                         related_name="maintenance_schedules")
    maintenance_type = models.CharField(max_length=200)
    scheduled_date   = models.DateField()
    completed_date   = models.DateField(null=True, blank=True)
    cost             = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    technician       = models.CharField(max_length=200, blank=True, null=True)
    notes            = models.TextField(blank=True, null=True)
    status           = models.CharField(max_length=20, choices=STATUS_CHOICES, default="scheduled")
    created_at       = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-scheduled_date"]

    def __str__(self):
        return f"{self.asset.name} – {self.maintenance_type} ({self.scheduled_date})"


# ═══════════════════════════════════════════════════════════════
# MODULE 1 — HR & PAYROLL
# ═══════════════════════════════════════════════════════════════

class Contract(models.Model):
    CONTRACT_TYPE_CHOICES = [
        ("permanent",  "Permanent"),
        ("temporary",  "Temporary"),
        ("contract",   "Fixed-Term Contract"),
        ("probation",  "Probation"),
        ("volunteer",  "Volunteer"),
    ]

    user          = models.ForeignKey("User", on_delete=models.CASCADE,
                                      related_name="contracts")
    school        = models.ForeignKey("School", on_delete=models.CASCADE,
                                      related_name="contracts")
    contract_type = models.CharField(max_length=20, choices=CONTRACT_TYPE_CHOICES,
                                     default="permanent")
    start_date    = models.DateField()
    end_date      = models.DateField(null=True, blank=True)
    basic_salary  = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    probation_end = models.DateField(null=True, blank=True)
    department    = models.CharField(max_length=100, blank=True, null=True)
    job_title     = models.CharField(max_length=100, blank=True, null=True)
    kra_pin       = models.CharField(max_length=20, blank=True, null=True,
                                     verbose_name="KRA PIN")
    nhif_number   = models.CharField(max_length=20, blank=True, null=True,
                                     verbose_name="NHIF Number")
    nssf_number   = models.CharField(max_length=20, blank=True, null=True,
                                     verbose_name="NSSF Number")
    bank_name     = models.CharField(max_length=100, blank=True, null=True)
    bank_account  = models.CharField(max_length=50, blank=True, null=True)
    notes         = models.TextField(blank=True, null=True)
    is_active     = models.BooleanField(default=True)
    created_at    = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.user.get_full_name()} – {self.contract_type} ({self.start_date})"


class LeaveRequest(models.Model):
    LEAVE_TYPE_CHOICES = [
        ("annual",        "Annual Leave"),
        ("sick",          "Sick Leave"),
        ("study",         "Study Leave"),
        ("compassionate", "Compassionate Leave"),
        ("maternity",     "Maternity Leave"),
        ("paternity",     "Paternity Leave"),
        ("unpaid",        "Unpaid Leave"),
    ]
    STATUS_CHOICES = [
        ("pending",   "Pending"),
        ("approved",  "Approved"),
        ("rejected",  "Rejected"),
        ("cancelled", "Cancelled"),
    ]

    user             = models.ForeignKey("User", on_delete=models.CASCADE,
                                         related_name="leave_requests")
    school           = models.ForeignKey("School", on_delete=models.CASCADE,
                                         related_name="leave_requests")
    leave_type       = models.CharField(max_length=20, choices=LEAVE_TYPE_CHOICES)
    start_date       = models.DateField()
    end_date         = models.DateField()
    days_count       = models.PositiveIntegerField(default=1)
    reason           = models.TextField()
    status           = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending")
    approved_by      = models.ForeignKey("User", on_delete=models.SET_NULL,
                                         null=True, blank=True,
                                         related_name="approved_leave_requests")
    rejection_reason = models.TextField(blank=True, null=True)
    created_at       = models.DateTimeField(default=timezone.now)
    updated_at       = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return (f"{self.user.get_full_name()} – {self.leave_type} "
                f"({self.start_date} to {self.end_date})")


class PayrollRecord(models.Model):
    user              = models.ForeignKey("User", on_delete=models.CASCADE,
                                          related_name="payroll_records")
    school            = models.ForeignKey("School", on_delete=models.CASCADE,
                                          related_name="payroll_records")
    month             = models.PositiveIntegerField(help_text="1–12")
    year              = models.PositiveIntegerField()
    basic_salary      = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    house_allowance   = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    transport_allow   = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    medical_allowance = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    other_allowances  = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    gross_salary      = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    nhif              = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    nssf              = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    paye              = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    sacco_loan        = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    other_deductions  = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    total_deductions  = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    net_salary        = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    is_paid           = models.BooleanField(default=False)
    paid_at           = models.DateTimeField(null=True, blank=True)
    notes             = models.TextField(blank=True, null=True)
    created_by        = models.ForeignKey("User", on_delete=models.SET_NULL,
                                          null=True, blank=True,
                                          related_name="created_payrolls")
    created_at        = models.DateTimeField(default=timezone.now)

    class Meta:
        unique_together = ("user", "school", "month", "year")
        ordering = ["-year", "-month"]

    def __str__(self):
        import calendar
        return (f"{self.user.get_full_name()} – "
                f"{calendar.month_name[self.month]} {self.year}")

    def calculate_and_save(self):
        self.gross_salary = (
            self.basic_salary + self.house_allowance + self.transport_allow
            + self.medical_allowance + self.other_allowances
        )
        self.total_deductions = (
            self.nhif + self.nssf + self.paye
            + self.sacco_loan + self.other_deductions
        )
        self.net_salary = self.gross_salary - self.total_deductions
        self.save()


# ═══════════════════════════════════════════════════════════════
# MODULE 2 — ACCOUNTING & CASHBOOK
# ═══════════════════════════════════════════════════════════════

class BankAccount(models.Model):
    school        = models.ForeignKey("School", on_delete=models.CASCADE,
                                      related_name="bank_accounts")
    name          = models.CharField(max_length=200,
                                     help_text="e.g. Main Account, Petty Cash")
    bank_name     = models.CharField(max_length=200)
    account_number = models.CharField(max_length=50, blank=True, null=True)
    branch        = models.CharField(max_length=200, blank=True, null=True)
    balance       = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    is_petty_cash = models.BooleanField(default=False)
    is_active     = models.BooleanField(default=True)
    created_at    = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} – {self.bank_name}"


class Expense(models.Model):
    CATEGORY_CHOICES = [
        ("salaries",          "Salaries & Wages"),
        ("utilities",         "Utilities (Electricity / Water)"),
        ("maintenance",       "Maintenance & Repairs"),
        ("transport",         "Transport"),
        ("teaching_materials","Teaching Materials"),
        ("food",              "Food & Catering"),
        ("insurance",         "Insurance"),
        ("rent",              "Rent"),
        ("stationery",        "Stationery & Office Supplies"),
        ("medical",           "Medical"),
        ("security",          "Security"),
        ("cleaning",          "Cleaning & Sanitation"),
        ("ict",               "ICT & Technology"),
        ("bank_charges",      "Bank Charges"),
        ("scholarships",      "Scholarships & Waivers"),
        ("events",            "Events & Activities"),
        ("other",             "Other"),
    ]
    PAYMENT_CHOICES = [
        ("cash",          "Cash"),
        ("mpesa",         "M-Pesa"),
        ("bank_transfer", "Bank Transfer"),
        ("cheque",        "Cheque"),
    ]

    school         = models.ForeignKey("School", on_delete=models.CASCADE,
                                       related_name="expenses")
    category       = models.CharField(max_length=50, choices=CATEGORY_CHOICES)
    amount         = models.DecimalField(max_digits=14, decimal_places=2)
    description    = models.TextField()
    vendor         = models.CharField(max_length=200, blank=True, null=True)
    reference      = models.CharField(max_length=100, blank=True, null=True)
    receipt_number = models.CharField(max_length=50, blank=True, null=True)
    payment_method = models.CharField(max_length=20, choices=PAYMENT_CHOICES, default="cash")
    bank_account   = models.ForeignKey(BankAccount, on_delete=models.SET_NULL,
                                       null=True, blank=True, related_name="expenses")
    date           = models.DateField()
    approved_by    = models.ForeignKey("User", on_delete=models.SET_NULL,
                                       null=True, blank=True, related_name="approved_expenses")
    created_by     = models.ForeignKey("User", on_delete=models.SET_NULL,
                                       null=True, blank=True, related_name="created_expenses")
    created_at     = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-date", "-created_at"]

    def __str__(self):
        return f"{self.get_category_display()} – KES {self.amount} ({self.date})"


class CashbookEntry(models.Model):
    ENTRY_TYPE_CHOICES = [
        ("income",  "Income"),
        ("expense", "Expense"),
    ]
    INCOME_CATEGORY_CHOICES = [
        ("fees",        "School Fees"),
        ("donations",   "Donations"),
        ("fundraising", "Fundraising"),
        ("grants",      "Government Grants"),
        ("rent_income", "Rent Income"),
        ("sale",        "Sale of Assets"),
        ("other",       "Other Income"),
    ]

    school         = models.ForeignKey("School", on_delete=models.CASCADE,
                                       related_name="cashbook_entries")
    entry_type     = models.CharField(max_length=10, choices=ENTRY_TYPE_CHOICES)
    category       = models.CharField(max_length=50)
    amount         = models.DecimalField(max_digits=14, decimal_places=2)
    description    = models.TextField()
    bank_account   = models.ForeignKey(BankAccount, on_delete=models.SET_NULL,
                                       null=True, blank=True, related_name="cashbook_entries")
    payment_method = models.CharField(max_length=20, blank=True, null=True)
    receipt_number = models.CharField(max_length=50, blank=True, null=True)
    reference      = models.CharField(max_length=100, blank=True, null=True)
    date           = models.DateField()
    created_by     = models.ForeignKey("User", on_delete=models.SET_NULL,
                                       null=True, blank=True, related_name="cashbook_created")
    created_at     = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-date", "-created_at"]

    def __str__(self):
        sign = "+" if self.entry_type == "income" else "-"
        return f"{sign}KES {self.amount} | {self.category} | {self.date}"


class Budget(models.Model):
    STATUS_CHOICES = [
        ("draft",    "Draft"),
        ("approved", "Approved"),
        ("locked",   "Locked"),
    ]

    school                = models.ForeignKey("School", on_delete=models.CASCADE,
                                              related_name="budgets")
    title                 = models.CharField(max_length=200)
    fiscal_year           = models.PositiveIntegerField()
    status                = models.CharField(max_length=20, choices=STATUS_CHOICES, default="draft")
    total_income_budget   = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total_expense_budget  = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    approved_by           = models.ForeignKey("User", on_delete=models.SET_NULL,
                                              null=True, blank=True, related_name="approved_budgets")
    created_by            = models.ForeignKey("User", on_delete=models.SET_NULL,
                                              null=True, blank=True, related_name="created_budgets")
    notes                 = models.TextField(blank=True, null=True)
    created_at            = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-fiscal_year", "-created_at"]

    def __str__(self):
        return f"{self.title} – {self.fiscal_year}"

    def net_budget(self):
        return float(self.total_income_budget) - float(self.total_expense_budget)


class BudgetLineItem(models.Model):
    ITEM_TYPE_CHOICES = [
        ("income",  "Income"),
        ("expense", "Expense"),
    ]

    budget          = models.ForeignKey(Budget, on_delete=models.CASCADE,
                                        related_name="line_items")
    item_type       = models.CharField(max_length=10, choices=ITEM_TYPE_CHOICES)
    item_name       = models.CharField(max_length=200)
    category        = models.CharField(max_length=100, blank=True, null=True)
    budgeted_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    notes           = models.TextField(blank=True, null=True)

    def __str__(self):
        return f"{self.item_name} – KES {self.budgeted_amount}"


# ═══════════════════════════════════════════════════════════════
# TUITION ROOM — Complete Standalone System
# ═══════════════════════════════════════════════════════════════

TR_SESSION_TYPE_CHOICES = [
    ('early_morning', 'Early Morning (5am–9am)'),
    ('mid_morning',   'Mid Morning (9am–11am)'),
    ('afternoon',     'Afternoon (12pm–3pm)'),
    ('evening',       'Evening (3pm–6pm)'),
    ('night',         'Night (7pm–9pm)'),
]

TR_SESSION_TIME_DATA = {
    'early_morning': ('05:00', '09:00', 4),
    'mid_morning':   ('09:00', '11:00', 2),
    'afternoon':     ('12:00', '15:00', 3),
    'evening':       ('15:00', '18:00', 3),
    'night':         ('19:00', '21:00', 2),
}


class TuitionRoomSubject(models.Model):
    school     = models.ForeignKey(School, on_delete=models.CASCADE, related_name='tuition_subjects')
    name       = models.CharField(max_length=100)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('school', 'name')
        ordering = ['name']

    def __str__(self):
        return self.name


class TuitionRoomTeacher(models.Model):
    school         = models.ForeignKey(School, on_delete=models.CASCADE, related_name='tuition_room_teachers')
    name           = models.CharField(max_length=150)
    phone          = models.CharField(max_length=20, blank=True)
    email          = models.EmailField(blank=True)
    subjects       = models.ManyToManyField('TuitionRoomSubject', blank=True, related_name='tuition_teachers')
    days_available = models.PositiveIntegerField(default=0, help_text='Days / months available for sessions')
    created_at     = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name

    def subjects_list(self):
        return ', '.join(self.subjects.values_list('name', flat=True))


class TuitionRoomSession(models.Model):
    school       = models.ForeignKey(School, on_delete=models.CASCADE, related_name='tuition_sessions')
    session_type = models.CharField(max_length=20, choices=TR_SESSION_TYPE_CHOICES)
    subject      = models.ForeignKey('TuitionRoomSubject', on_delete=models.SET_NULL,
                                     null=True, blank=True, related_name='sessions')
    teacher      = models.ForeignKey('TuitionRoomTeacher', on_delete=models.SET_NULL,
                                     null=True, blank=True, related_name='sessions')
    date         = models.DateField()
    is_recurring = models.BooleanField(default=False)
    created_at   = models.DateTimeField(auto_now_add=True)

    @property
    def time_range(self):
        d = TR_SESSION_TIME_DATA.get(self.session_type, ('', '', 0))
        return f"{d[0]}–{d[1]}"

    @property
    def hours(self):
        return TR_SESSION_TIME_DATA.get(self.session_type, ('', '', 0))[2]

    @property
    def is_active(self):
        return self.date >= timezone.now().date()

    @property
    def status_display(self):
        return 'Daily' if self.is_recurring else 'Once'

    def __str__(self):
        subj = str(self.subject) if self.subject else 'No Subject'
        return f"{self.get_session_type_display()} — {subj} ({self.date})"


class TuitionRoomStudent(models.Model):
    GENDER_CHOICES = [('Male', 'Male'), ('Female', 'Female'), ('Other', 'Other')]

    school          = models.ForeignKey(School, on_delete=models.CASCADE, related_name='tuition_room_students')
    name            = models.CharField(max_length=150)
    sessions        = models.ManyToManyField('TuitionRoomSession', blank=True, related_name='enrolled_students')
    gender          = models.CharField(max_length=10, choices=GENDER_CHOICES, blank=True)
    grade_level     = models.CharField(max_length=50, blank=True)
    teacher         = models.ForeignKey('TuitionRoomTeacher', on_delete=models.SET_NULL,
                                        null=True, blank=True)
    date_registered = models.DateField()
    created_at      = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class TuitionRoomAssessment(models.Model):
    school            = models.ForeignKey(School, on_delete=models.CASCADE, related_name='tuition_assessments')
    name              = models.CharField(max_length=200)
    subject           = models.ForeignKey('TuitionRoomSubject', on_delete=models.SET_NULL,
                                          null=True, blank=True)
    examiner_name     = models.CharField(max_length=150)
    invigilator       = models.ForeignKey('TuitionRoomTeacher', on_delete=models.SET_NULL,
                                          null=True, blank=True)
    date              = models.DateField()
    start_time        = models.TimeField(null=True, blank=True)
    end_time          = models.TimeField(null=True, blank=True)
    assigned_students = models.ManyToManyField('TuitionRoomStudent', blank=True,
                                                related_name='assessments')
    created_at        = models.DateTimeField(auto_now_add=True)

    @property
    def status(self):
        return 'Done' if self.date < timezone.now().date() else 'Due'

    def __str__(self):
        return self.name


class TuitionLiveClass(models.Model):
    """A live (synchronous) tuition class.

    Every class gets a unique Jitsi room so tutors can hold real-time video
    classes with students — audio, video, screen sharing and chat — straight
    from the tuition room.
    """

    STATUS_CHOICES = [
        ("scheduled", "Scheduled"),
        ("live", "Live"),
        ("ended", "Ended"),
        ("cancelled", "Cancelled"),
    ]

    school = models.ForeignKey(
        School, on_delete=models.CASCADE, related_name="tuition_live_classes")
    subject = models.ForeignKey(
        "TuitionRoomSubject", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="live_classes")
    teacher = models.ForeignKey(
        "TuitionRoomTeacher", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="live_classes")
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    date = models.DateField()
    start_time = models.TimeField()
    duration_minutes = models.PositiveIntegerField(default=60)
    room_name = models.SlugField(max_length=120, unique=True)
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default="scheduled")
    students = models.ManyToManyField(
        "TuitionRoomStudent", blank=True, related_name="live_classes")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-start_time"]

    def __str__(self):
        return self.title

    @property
    def end_time(self):
        from datetime import datetime, timedelta
        start = datetime.combine(self.date, self.start_time)
        return (start + timedelta(minutes=self.duration_minutes)).time()

    @property
    def is_live(self):
        from datetime import datetime
        now = datetime.now()
        start = datetime.combine(self.date, self.start_time)
        end = datetime.combine(self.date, self.end_time)
        return self.status == "live" or (
            self.status == "scheduled" and start <= now <= end)

    @property
    def status_display(self):
        if self.is_live:
            return "Live"
        if self.status == "cancelled":
            return "Cancelled"
        if self.status == "ended":
            return "Ended"
        return "Scheduled"


class TuitionRoomQuestion(models.Model):
    TYPE_CHOICES = [('mcq', 'Multiple Choice'), ('short', 'Short Answer')]

    assessment     = models.ForeignKey(TuitionRoomAssessment, on_delete=models.CASCADE,
                                       related_name='questions')
    question_text  = models.TextField()
    question_type  = models.CharField(max_length=10, choices=TYPE_CHOICES, default='mcq')
    marks          = models.PositiveIntegerField(default=1)
    choice_a       = models.CharField(max_length=400, blank=True)
    choice_b       = models.CharField(max_length=400, blank=True)
    choice_c       = models.CharField(max_length=400, blank=True)
    choice_d       = models.CharField(max_length=400, blank=True)
    correct_answer = models.CharField(max_length=400, blank=True,
                                      help_text='A/B/C/D for MCQ; full text for short answer')

    def __str__(self):
        return f"Q{self.pk}: {self.question_text[:60]}"


class TuitionStudentResult(models.Model):
    assessment   = models.ForeignKey(TuitionRoomAssessment, on_delete=models.CASCADE,
                                     related_name='results')
    student      = models.ForeignKey(TuitionRoomStudent, on_delete=models.CASCADE)
    score        = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    is_absent    = models.BooleanField(default=False)
    submitted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('assessment', 'student')

    def __str__(self):
        return f"{self.student} — {self.assessment}: {self.score}"


class TuitionAttendanceRecord(models.Model):
    STATUS_CHOICES = [('Present', 'Present'), ('Absent', 'Absent')]

    student    = models.ForeignKey(TuitionRoomStudent, on_delete=models.CASCADE,
                                   related_name='tuition_attendance')
    session    = models.ForeignKey(TuitionRoomSession, on_delete=models.CASCADE,
                                   related_name='attendance_records')
    date       = models.DateField()
    status     = models.CharField(max_length=10, choices=STATUS_CHOICES, default='Present')
    marked_by  = models.CharField(max_length=150, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('student', 'session', 'date')

    def __str__(self):
        return f"{self.student} — {self.date}: {self.status}"


class TuitionRoomFeeStructure(models.Model):
    session    = models.ForeignKey(TuitionRoomSession, on_delete=models.CASCADE,
                                   related_name='fee_structures')
    item_name  = models.CharField(max_length=200)
    amount     = models.DecimalField(max_digits=10, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.item_name} — KES {self.amount}"


class TuitionRoomPayment(models.Model):
    school     = models.ForeignKey(School, on_delete=models.CASCADE,
                                   related_name='tuition_room_payments')
    student    = models.ForeignKey(TuitionRoomStudent, on_delete=models.CASCADE,
                                   related_name='tuition_payments')
    session    = models.ForeignKey(TuitionRoomSession, on_delete=models.CASCADE,
                                   related_name='tr_payments')
    item       = models.CharField(max_length=200, blank=True)
    amount     = models.DecimalField(max_digits=10, decimal_places=2)
    date_paid  = models.DateField(auto_now_add=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.student} — KES {self.amount}"


class TuitionTeacherAccess(models.Model):
    """Per-teacher section access for the Tuition Room."""
    teacher        = models.OneToOneField(TuitionRoomTeacher, on_delete=models.CASCADE,
                                          related_name='access')
    can_subjects   = models.BooleanField(default=False)
    can_teachers   = models.BooleanField(default=False)
    can_sessions   = models.BooleanField(default=False)
    can_students   = models.BooleanField(default=False)
    can_assessment = models.BooleanField(default=False)
    can_timetable  = models.BooleanField(default=False)
    can_attendance = models.BooleanField(default=False)
    can_finance    = models.BooleanField(default=False)
    can_admin      = models.BooleanField(default=False)
    can_analytics  = models.BooleanField(default=False)

    def __str__(self):
        return f"Access: {self.teacher}"


# =========================================================
# STAFF MANAGEMENT (School staff registry with documents)
# =========================================================
class StaffRecord(models.Model):
    """A school staff member with their role and supporting documents.

    Scoped to School so each school in the multi-tenant system keeps its
    own staff records and cannot see another school's data.
    """

    ROLE_CHOICES = [
        ("Teacher", "Teacher"),
        ("Accountant", "Accountant"),
        ("Support Staff", "Support Staff"),
        ("Store Manager", "Store Manager"),
        ("Herdsman", "Herdsman"),
        ("Mentor", "Mentor"),
        ("Secretary", "Secretary"),
    ]

    school = models.ForeignKey(
        "School",
        on_delete=models.CASCADE,
        related_name="staff_records"
    )

    # When a Teacher exists, they automatically appear as staff (role
    # "Teacher"). Null for manually-added staff records.
    teacher = models.OneToOneField(
        "Teacher",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staff_record"
    )
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staff_record",
    )

    name = models.CharField(max_length=255)

    role = models.CharField(
        max_length=50,
        choices=ROLE_CHOICES
    )

    email = models.EmailField(null=True, blank=True)

    phone = models.CharField(
        max_length=30,
        null=True,
        blank=True
    )

    national_id = models.CharField(
        max_length=30,
        null=True,
        blank=True,
        verbose_name="National ID Number"
    )

    # Uploaded documents (PDF/image). Both optional at creation time.
    police_clearance = models.FileField(
        upload_to="staff_documents/police_clearance/",
        null=True,
        blank=True,
        verbose_name="Police Clearance Certificate"
    )

    national_id_file = models.FileField(
        upload_to="staff_documents/national_id/",
        null=True,
        blank=True,
        verbose_name="National ID Document"
    )

    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.get_role_display()})"


# =========================================================
# TEACHERS ARE STAFF AUTOMATICALLY
# =========================================================
def _teacher_staff_defaults(teacher):
    """Default StaffRecord fields derived from a Teacher record."""
    name = (teacher.full_name or "").strip() or None
    if not name and teacher.user_id:
        name = (teacher.user.get_full_name() or "").strip() or teacher.user.username
    return {
        "name": name or f"Teacher {teacher.pk}",
        "role": "Teacher",
        "email": teacher.email,
        "user": teacher.user,
    }


def _apply_teacher_staff_defaults(rec, teacher):
    """Keep an existing teacher-linked staff record's name/email in sync
    (the admin's role choice is respected after creation)."""
    defaults = _teacher_staff_defaults(teacher)
    changed = False
    for field in ("name", "email", "user"):
        if defaults[field] is not None and getattr(rec, field) != defaults[field]:
            setattr(rec, field, defaults[field])
            changed = True
    if changed:
        rec.save(update_fields=["name", "email", "user"])


def sync_teachers_to_staff(school):
    """Backfill: ensure every Teacher of the school has a StaffRecord
    (role 'Teacher') so teachers show up in the staff table."""
    created = 0
    for teacher in Teacher.objects.filter(school=school):
        rec, was_created = StaffRecord.objects.get_or_create(
            school=school,
            teacher=teacher,
            defaults=_teacher_staff_defaults(teacher),
        )
        if was_created:
            created += 1
        else:
            _apply_teacher_staff_defaults(rec, teacher)
    return created


@receiver(post_save, sender=Teacher)
def sync_teacher_to_staff_record(sender, instance, created, **kwargs):
    """New/updated teachers appear in the staff registry automatically."""
    if not instance.school_id:
        return
    rec, was_created = StaffRecord.objects.get_or_create(
        school_id=instance.school_id,
        teacher=instance,
        defaults=_teacher_staff_defaults(instance),
    )
    if not was_created:
        _apply_teacher_staff_defaults(rec, instance)


# =========================================================
# STAFF PERMISSIONS (staff + teachers, enforced by admin)
# =========================================================
# =========================================================
# STAFF -> LOGIN USER RESOLUTION (CONTRACTS / LEAVE / PAYROLL)
# =========================================================
def resolve_staff_user(staff):
    """Return the login User behind a StaffRecord.

    Prefers the teacher's linked account, then an existing account matching
    the staff email, and finally provisions a minimal account (unusable
    password) so HR features that key off User (contracts, leave, payroll)
    work for every staff member, including teachers.
    """
    import re as _re
    from django.contrib.auth import get_user_model as _gum
    User = _gum()

    # 1) Teacher-linked record -> the teacher's login account
    if staff.teacher_id:
        teacher = staff.teacher
        if teacher is not None and teacher.user_id:
            return teacher.user

    # 2) Existing account matching the staff email
    if staff.email:
        match = User.objects.filter(email__iexact=staff.email).first()
        if match is not None:
            return match

    # 3) Provision a minimal account (username from email or name).
    #    Idempotent: if a previous call already provisioned an account for
    #    this staff member (no email, derived username), reuse it instead of
    #    creating yet another account on every call.
    base = (staff.email or staff.name or "").strip()
    username = _re.sub(r"[^A-Za-z0-9_.]+", "_", base.split("@")[0]).strip("_")[:30]
    if not username:
        username = f"staff{staff.pk}"
    prior = User.objects.filter(username__iexact=username).first()
    if prior is not None and not prior.email:
        return prior
    candidate, n = username, 1
    while User.objects.filter(username=candidate).exists():
        n += 1
        candidate = f"{username[:28]}_{n}"
    parts = (staff.name or "").strip().split(" ", 1)
    first = parts[0] if parts else ""
    last = parts[1] if len(parts) > 1 else ""
    return User.objects.create_user(
        username=candidate,
        password=None,
        email=staff.email or "",
        first_name=first or "",
        last_name=last or "",
        is_staff=True,
    )


class StaffPermission(models.Model):
    """Permissions for a StaffRecord. Teachers are staff automatically, and
    TeacherPermission continues to drive the teacher dashboard sidebar."""

    staff = models.OneToOneField(
        "StaffRecord",
        on_delete=models.CASCADE,
        related_name="staffpermission"
    )

    can_upload_marks = models.BooleanField(default=False)
    can_view_results = models.BooleanField(default=False)
    can_manage_students = models.BooleanField(default=False)
    can_manage_exams = models.BooleanField(default=False)
    can_manage_fees = models.BooleanField(default=False)
    can_view_analytics = models.BooleanField(default=False)
    can_mark_attendance = models.BooleanField(default=False)
    can_view_fee_records = models.BooleanField(default=False)
    can_view_exam_results = models.BooleanField(default=False)
    can_view_teacher_records = models.BooleanField(default=False)
    can_view_attendance_records = models.BooleanField(default=False)
    can_manage_elections = models.BooleanField(default=False)
    can_upload_summary = models.BooleanField(default=False)
    can_add_fee_payment = models.BooleanField(default=False)
    can_log_attendance = models.BooleanField(default=False)
    can_apply_off_duty = models.BooleanField(default=False)

    can_manage_staff = models.BooleanField(default=False)
    can_manage_teachers = models.BooleanField(default=False)
    can_access_library = models.BooleanField(default=False)
    can_view_timetable = models.BooleanField(default=False)
    can_manage_classes = models.BooleanField(default=False)
    can_manage_subjects = models.BooleanField(default=False)
    can_manage_streams = models.BooleanField(default=False)
    can_view_events = models.BooleanField(default=False)
    can_access_alumni = models.BooleanField(default=False)
    can_export_results = models.BooleanField(default=False)
    can_view_teacher_attendance = models.BooleanField(default=False)
    can_manage_accounts = models.BooleanField(default=False)
    can_upload_documents = models.BooleanField(default=False)
    can_manage_tuition = models.BooleanField(default=False)
    can_manage_assets = models.BooleanField(default=False)
    can_manage_hr = models.BooleanField(default=False)
    can_manage_accounting = models.BooleanField(default=False)
    can_manage_accountant = models.BooleanField(default=False)
    can_access_transport = models.BooleanField(default=False)
    can_access_health = models.BooleanField(default=False)
    can_access_communication = models.BooleanField(default=False)
    can_access_erp = models.BooleanField(default=False)
    can_access_sports = models.BooleanField(default=False)
    can_manage_approvals = models.BooleanField(default=False)
    can_access_curriculum = models.BooleanField(default=False)
    can_manage_curriculum = models.BooleanField(default=False)

    def __str__(self):
        return f"Permissions for {self.staff.name}"


@receiver(post_save, sender=StaffRecord)
def create_staff_permission(sender, instance, created, **kwargs):
    StaffPermission.objects.get_or_create(staff=instance)
