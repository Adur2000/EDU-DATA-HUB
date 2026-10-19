from django.contrib import admin
from django.http import HttpResponse
from io import BytesIO
import openpyxl
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from .models import (
    Exam, Fee, School, SchoolClass, Teacher, Subject, Student,
    Result, SchoolAdmin, User, Election, Candidate, Vote
)
from .utils import performance_level  # grading helper
from django import forms
from .models import School, Subject, Teacher, Exam, Result

from .models import TuitionTeacher, TuitionAssignment

# -----------------------
# EXPORT FUNCTION
# -----------------------
def export_results(modeladmin, request, queryset):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    schools = School.objects.all()
    for school in schools:
        ws = wb.create_sheet(title=school.name[:30])
        ws.merge_cells('A1:T22')
        ws['A1'] = f"{school.name} GRADE 9 MID-TERM 1 EXAM RESULTS"

        subject_headers = ["ENG", "KIS", "MAT", "INT/SCI", "PRETECH", "CRE", "SST", "AGRIC/NUT", "CAS"]
        headers = ["S/NO", "NAMES OF THE LEARNERS"]
        for i, subj in enumerate(subject_headers, start=1):
            headers.append(subj)
            headers.append(f"PL{i}")
        headers.extend(["TOT", "TOT POINTS", "LP"])
        ws.append(headers)

        students = Student.objects.filter(school=school)
        for idx, student in enumerate(students, start=1):
            row = [idx, student.name]
            total_marks = 0
            total_points = 0

            for subj in subject_headers:
                res = queryset.filter(student=student, subject__name=subj).first()
                if res:
                    marks = res.marks
                    pl = performance_level(marks)
                else:
                    marks = ""
                    pl = ""
                row.append(marks)
                row.append(pl)

                if marks != "":
                    total_marks += marks
                    total_points += POINTS_MAP.get(pl, 0)  # engine-consistent legacy map

            row.append(total_marks)
            row.append(total_points)
            row.append(performance_level(total_marks/len(subject_headers)) if subject_headers else "")
            ws.append(row)

    output = BytesIO()
    wb.save(output)
    output.seek(0)

    response = HttpResponse(
        output.read(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    response['Content-Disposition'] = 'attachment; filename=exam_results.xlsx'
    return response

export_results.short_description = "Export results grouped by school"


# -----------------------
# ADMIN RESTRICTIONS
# -----------------------
class StudentAdmin(admin.ModelAdmin):
    def get_queryset(self, request):
        qs = super().get_queryset(request)
        if request.user.is_superuser:
            return qs
        try:
            teacher = Teacher.objects.get(user=request.user)
            return qs.filter(school=teacher.school)
        except Teacher.DoesNotExist:
            return qs.none()


class ResultAdmin(admin.ModelAdmin):
    actions = [export_results]

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        if request.user.is_superuser:
            return qs
        try:
            teacher = Teacher.objects.get(user=request.user)
            return qs.filter(student__school=teacher.school)
        except Teacher.DoesNotExist:
            return qs.none()

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "subject" and not request.user.is_superuser:
            try:
                teacher = Teacher.objects.get(user=request.user)
                kwargs["queryset"] = Subject.objects.filter(school=teacher.school)
            except Teacher.DoesNotExist:
                kwargs["queryset"] = Subject.objects.none()
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


# -----------------------
# ROLE-AWARE ADMIN CLASSES
# -----------------------


class TeacherForm(forms.ModelForm):
    password = forms.CharField(widget=forms.PasswordInput)

    class Meta:
        model = Teacher
        fields = ("full_name", "email", "password", "school", "tsc_number", "subjects")

    def save(self, commit=True):
        teacher = super().save(commit=False)
        if not hasattr(teacher, "user") or teacher.user is None:
            if teacher.email:
                teacher.user = User.objects.create_user(
                    username=self.cleaned_data["email"],
                    email=self.cleaned_data["email"],
                    password=self.cleaned_data["password"] or "changeme123",
                    first_name=self.cleaned_data["full_name"].split()[0],
                    last_name=" ".join(self.cleaned_data["full_name"].split()[1:]),
                    role="teacher",
                    school=self.cleaned_data["school"]
                )
        if commit:
            teacher.save()
            self.save_m2m()  # ✅ ensures subjects ManyToMany is saved
        return teacher

@admin.register(Teacher)
class TeacherAdmin(admin.ModelAdmin):
    list_display = ("full_name", "email", "school")
    search_fields = ("full_name", "email")
    list_filter = ("school",)
    filter_horizontal = ("subjects",)
    fields = ("full_name", "email", "password", "school", "tsc_number", "subjects")


@admin.register(SchoolAdmin)
class SchoolAdminAdmin(admin.ModelAdmin):
    list_display = ("user", "school")

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "user":
            kwargs["queryset"] = User.objects.filter(role="admin")
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


# -----------------------
# CUSTOM USER ADMIN
# -----------------------
@admin.register(User)
class CustomUserAdmin(BaseUserAdmin):
    list_display = ("username", "email", "first_name", "last_name", "role", "school", "is_staff", "is_superuser")
    fieldsets = BaseUserAdmin.fieldsets + (
        ("Role and School", {"fields": ("role", "school")}),
    )


# -----------------------
# REGISTER OTHER MODELS
# -----------------------
@admin.register(School)
class SchoolAdmin(admin.ModelAdmin):
    # search_fields is required so other ModelAdmins can use
    # autocomplete_fields on their school FK (admin.E040).
    list_display = ("name", "code", "tenant_mode")
    search_fields = ("name", "code")
    ordering = ("name",)


admin.site.register(Subject)
admin.site.register(Student, StudentAdmin)
admin.site.register(Exam)
admin.site.register(Result, ResultAdmin)

@admin.register(SchoolClass)
class SchoolClassAdmin(admin.ModelAdmin):
    list_display = ("name", "school", "teacher", "prefect")


@admin.register(Fee)
class FeeAdmin(admin.ModelAdmin):
    list_display = ("student", "amount", "date_paid")
    list_filter = ("date_paid", "student__student_class")
    search_fields = ("student__name",)


@admin.register(Election)
class ElectionAdmin(admin.ModelAdmin):
    list_display = ("title", "election_type", "start_date", "end_date")
    search_fields = ("title",)
    list_filter = ("election_type", "start_date", "end_date")


@admin.register(Candidate)
class CandidateAdmin(admin.ModelAdmin):
    list_display = ("name", "election", "student", "staff")
    search_fields = ("name",)
    list_filter = ("election",)


@admin.register(Vote)
class VoteAdmin(admin.ModelAdmin):
    list_display = ("election", "candidate", "voter", "timestamp")
    list_filter = ("election", "candidate")
    search_fields = ("voter__username",)




admin.site.register(TuitionTeacher)
admin.site.register(TuitionAssignment)