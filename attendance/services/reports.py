from io import BytesIO

from django.utils import timezone

from attendance.models import AttendanceRecord, AttendanceSession


def report_totals(rows):
    counts = {status: 0 for status, _label in AttendanceRecord.Status.choices}
    for record in rows:
        counts[record.status] = counts.get(record.status, 0) + 1
    denominator = counts["present"] + counts["late"] + counts["absent"]
    attended = counts["present"] + counts["late"]
    return {
        **counts,
        "total": sum(counts.values()),
        "attendance_percentage": round(attended * 100 / denominator, 1) if denominator else 0.0,
    }


def get_report_rows(*, user, course=None, start_date=None, end_date=None):
    records = AttendanceRecord.objects.filter(
        session__status__in=[AttendanceSession.State.CLOSED, AttendanceSession.State.EXPIRED]
    ).select_related("student", "session__course__subject", "session__course__teacher")
    if user.role == "student":
        records = records.filter(student=user)
    elif user.role == "teacher" and not user.is_superuser:
        records = records.filter(session__course__teacher=user)
    if course:
        records = records.filter(session__course=course)
    if start_date:
        records = records.filter(session__started_at__date__gte=start_date)
    if end_date:
        records = records.filter(session__started_at__date__lte=end_date)
    return records.order_by("session__started_at", "student__last_name")


def build_excel(rows):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Attendance"
    sheet.append(["Student", "Student number", "Course", "Session date", "Status", "Source", "Location verified"])
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F4E78")
    for record in rows:
        sheet.append([
            record.student.get_full_name() or record.student.username,
            record.student.student_number or "",
            str(record.session.course),
            timezone.localtime(record.session.started_at).strftime("%Y-%m-%d %H:%M"),
            record.get_status_display(),
            record.get_source_display(),
            "Yes" if record.location_verified else "No",
        ])
    totals = report_totals(rows)
    sheet.append([])
    sheet.append(["Summary"])
    sheet.append(["Total records", totals["total"]])
    sheet.append(["Present", totals["present"]])
    sheet.append(["Late", totals["late"]])
    sheet.append(["Absent", totals["absent"]])
    sheet.append(["Excused", totals["excused"]])
    sheet.append(["Attendance percentage", f'{totals["attendance_percentage"]}%'])
    for column in sheet.columns:
        width = min(max(max(len(str(cell.value or "")) for cell in column) + 2, 12), 36)
        sheet.column_dimensions[column[0].column_letter].width = width
    output = BytesIO()
    workbook.save(output)
    output.seek(0)
    return output


def build_pdf(rows, *, title="AttendEase attendance report"):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    output = BytesIO()
    doc = SimpleDocTemplate(output, pagesize=landscape(A4), title=title)
    data = [["Student", "Course", "Date", "Status", "Source"]]
    for record in rows:
        data.append([
            record.student.get_full_name() or record.student.username,
            str(record.session.course),
            timezone.localtime(record.session.started_at).strftime("%Y-%m-%d %H:%M"),
            record.get_status_display(),
            record.get_source_display(),
        ])
    table = Table(data, repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1f4e78")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#dbe3ec")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f4f7fb")]),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    totals = report_totals(rows)
    summary = Paragraph(
        "Summary: "
        f'{totals["total"]} records · {totals["present"]} present · {totals["late"]} late · '
        f'{totals["absent"]} absent · {totals["excused"]} excused · '
        f'{totals["attendance_percentage"]}% attendance',
        getSampleStyleSheet()["BodyText"],
    )
    doc.build([Paragraph(title, getSampleStyleSheet()["Title"]), Spacer(1, 12), table, Spacer(1, 12), summary])
    output.seek(0)
    return output
