from django.contrib import admin

from .models import (
    AcademicCalendar, AcademicWeek, CalendarAdoption, Curriculum,
    CurriculumAdoption, CurriculumDocument,
    CurriculumLevel, CurriculumSection, CurriculumVersion, Grade,
    AIUsageEvent, LearningArea, LessonPlan, SchemeEntry, SchemeOfWork,
)


@admin.register(CurriculumDocument)
class CurriculumDocumentAdmin(admin.ModelAdmin):
    list_display = ("title", "grade", "learning_area", "status", "page_count", "created_at")
    list_filter = ("status", "grade", "learning_area")
    search_fields = ("title", "publisher", "extracted_text")


admin.site.register([
    Curriculum, CurriculumVersion, CurriculumLevel, Grade, LearningArea,
    CurriculumSection, AcademicCalendar, AcademicWeek, SchemeOfWork,
    SchemeEntry, LessonPlan, AIUsageEvent, CurriculumAdoption, CalendarAdoption,
])