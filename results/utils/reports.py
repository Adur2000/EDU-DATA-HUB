from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from datetime import date

from results.models import SchoolSubscription, School, Student, Teacher


def generate_school_report(school):

    filename = f"media/reports/{school.name}_report.pdf"
    doc = SimpleDocTemplate(filename)

    styles = getSampleStyleSheet()
    elements = []

    # ================= TITLE =================
    title = Paragraph(f"<b>{school.name} - SaaS REPORT</b>", styles["Title"])
    elements.append(title)
    elements.append(Spacer(1, 12))

    # ================= KPI DATA =================
    students = Student.objects.filter(school=school).count()
    teachers = Teacher.objects.filter(school=school).count()

    sub = SchoolSubscription.objects.filter(school=school).first()

    revenue = 0
    if sub and sub.is_active:
        revenue = 1000  # replace with real billing logic later

    growth = "10%"  # placeholder for analytics
    churn_risk = "Low"

    # ================= TABLE DATA =================
    data = [
        ["Metric", "Value"],
        ["School Name", school.name],
        ["Students", students],
        ["Teachers", teachers],
        ["Revenue (KES)", revenue],
        ["Plan", sub.plan_type if sub else "None"],
        ["Start Date", sub.start_date if sub else "-"],
        ["End Date", sub.end_date if sub else "-"],
        ["Days Left", sub.days_left() if sub else 0],
        ["Growth", growth],
        ["Churn Risk", churn_risk],
        ["Generated On", date.today()],
    ]

    table = Table(data)

    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#185a9d")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
        ("BACKGROUND", (0, 1), (-1, -1), colors.whitesmoke),
        ("PADDING", (0, 0), (-1, -1), 8),
    ]))

    elements.append(table)

    doc.build(elements)

    return filename