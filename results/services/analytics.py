from django.db.models import Count, Avg, Sum

def get_school_metrics(school):

    students = Student.objects.filter(school=school)
    teachers = Teacher.objects.filter(school=school)
    results = Result.objects.filter(student__school=school)

    return {
        "students": students.count(),
        "teachers": teachers.count(),
        "results": results.count(),
        "avg_score": results.aggregate(avg=Avg("marks"))["avg"] or 0,
        "pass_rate": results.filter(marks__gte=50).count(),
        "fail_rate": results.filter(marks__lt=50).count(),
    }