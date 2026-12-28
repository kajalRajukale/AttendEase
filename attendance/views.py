import logging
from datetime import timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, PasswordResetCompleteView, PasswordResetConfirmView, PasswordResetDoneView, PasswordResetView
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import Error as DatabaseError, IntegrityError, connection, transaction
from django.db.models import Count, Q
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.core.files.base import ContentFile
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST
from django.views.generic import TemplateView
from django.core.paginator import Paginator

from attendance.decorators import is_course_teacher, role_required
from attendance.forms import (
    AttendanceSessionForm,
    AttendanceSubmitForm,
    CorrectionRequestForm,
    LeaveRequestForm,
    ManualAttendanceForm,
    ReportForm,
    ReviewNoteForm,
    UserLoginForm,
)
from attendance.models import (
    AIInteraction,
    Alert,
    AttendanceRecord,
    AttendanceSession,
    AuditEvent,
    CourseOffering,
    CorrectionRequest,
    Enrollment,
    LeaveRequest,
    ReportJob,
    TimetableSlot,
    User,
)
from attendance.rate_limit import rate_limit
from attendance.services.attendance import attendance_summary, close_session, delete_session, refresh_low_attendance_alerts, submit_attendance
from attendance.services.configuration import low_attendance_threshold
from attendance.services.integrations import get_ai_provider
from attendance.services.qr import checkin_url, email_configured, qr_data_uri, send_session_qr, verify_session_token
from attendance.services.reports import build_excel, build_pdf, get_report_rows
from attendance.services.workflows import decide_correction, decide_leave

logger = logging.getLogger("django.request")


class RateLimitedLoginView(LoginView):
    template_name = "registration/login.html"
    authentication_form = UserLoginForm

    # Per account against guessing; the per-IP limit is higher because a class signs in from one campus IP.
    @rate_limit(limit=100, period=60, key_prefix="login-ip")
    @rate_limit(limit=10, period=60, key_prefix="login", field="username")
    def dispatch(self, request, *args, **kwargs):
        return super().dispatch(request, *args, **kwargs)


class AttendEasePasswordResetView(PasswordResetView):
    template_name = "registration/password_reset_form.html"
    email_template_name = "registration/password_reset_email.html"
    subject_template_name = "registration/password_reset_subject.txt"
    success_url = "/password-reset/done/"


class AttendEasePasswordResetDoneView(PasswordResetDoneView):
    template_name = "registration/password_reset_done.html"


class AttendEasePasswordResetConfirmView(PasswordResetConfirmView):
    template_name = "registration/password_reset_confirm.html"
    success_url = "/password-reset/complete/"


class AttendEasePasswordResetCompleteView(PasswordResetCompleteView):
    template_name = "registration/password_reset_complete.html"


@login_required
@require_POST
def logout_view(request):
    logout(request)
    messages.success(request, "You have signed out.")
    return redirect("login")


@login_required
def role_dashboard(request):
    if request.user.role == User.Role.ADMIN or request.user.is_superuser:
        return redirect("admin_dashboard")
    if request.user.role == User.Role.TEACHER:
        return redirect("teacher_dashboard")
    return redirect("student_dashboard")


@role_required(User.Role.STUDENT)
def student_dashboard(request):
    user = request.user
    today = timezone.localdate()
    courses = CourseOffering.objects.filter(enrollments__student=user, is_active=True).select_related("subject", "teacher").distinct()
    slots = TimetableSlot.objects.filter(
        course__in=courses,
        day_of_week=today.weekday(),
        is_active=True,
        effective_from__lte=today,
    ).filter(Q(effective_until__isnull=True) | Q(effective_until__gte=today)).select_related("course__subject", "course__teacher", "room")
    today_classes = [{
        "start_time": slot.start_time,
        "end_time": slot.end_time,
        "course_name": slot.course.subject.name,
        "teacher_name": slot.course.teacher.get_full_name() or slot.course.teacher.username,
        "room": slot.room.name,
        "status_label": "Scheduled",
        "status_class": "primary",
    } for slot in slots]

    open_checkins = list(
        AttendanceSession.objects.filter(
            course__in=courses, status=AttendanceSession.State.OPEN, expires_at__gt=timezone.now(), qr_sent_at__isnull=False
        ).exclude(records__student=user).select_related("course__subject", "room")
    )
    for session in open_checkins:
        session.checkin_url = checkin_url(request, session)
        session.qr_code_url = qr_data_uri(session.checkin_url)

    records = AttendanceRecord.objects.filter(student=user).select_related("session__course__subject").prefetch_related("correction_requests")
    all_records = list(records.filter(session__status__in=[AttendanceSession.State.CLOSED, AttendanceSession.State.EXPIRED]))
    threshold = low_attendance_threshold()
    low_attendance_courses = []
    attended = sum(item.status in {AttendanceRecord.Status.PRESENT, AttendanceRecord.Status.LATE} for item in all_records)
    total = sum(item.status != AttendanceRecord.Status.EXCUSED for item in all_records)
    for course in courses:
        course_records = [item for item in all_records if item.session.course_id == course.pk]
        summary = attendance_summary(course_records, threshold=threshold)
        if summary["at_risk"]:
            low_attendance_courses.append({
                "name": course.subject.name,
                "percentage": summary["percentage"],
                "message": f"{summary['attended']} of {summary['total']} sessions attended. Reach out to your teacher for support.",
            })
    refresh_low_attendance_alerts(user, threshold=threshold)
    recent_attendance = records.order_by("-submitted_at")[:8]
    return render(request, "dashboards/student.html", {
        "open_checkins": open_checkins,
        "today_classes": today_classes,
        "recent_attendance": recent_attendance,
        "low_attendance_courses": low_attendance_courses,
        "attendance_attended": attended,
        "attendance_total": total,
        "attendance_percentage": round(attended * 100 / total, 1) if total else 0,
        "courses_count": courses.count(),
        "alerts": user.alerts.filter(is_read=False)[:5],
    })


@role_required(User.Role.STUDENT)
@require_POST
def alert_read(request, alert_id):
    alert = get_object_or_404(Alert, pk=alert_id, student=request.user)
    alert.is_read = True
    alert.save(update_fields=["is_read"])
    return redirect("student_dashboard")


@role_required(User.Role.TEACHER)
def teacher_dashboard(request):
    courses = CourseOffering.objects.filter(teacher=request.user, is_active=True).select_related("subject")
    today = timezone.localdate()
    sessions_today = list(AttendanceSession.objects.filter(course__in=courses, started_at__date=today).select_related("course__subject", "room").annotate(record_count=Count("records")).order_by("-started_at"))
    for session in sessions_today:
        session.course_name = session.course.subject.name
        session.status_class = "success" if session.is_open else "secondary"
        session.status_label = "Open" if session.is_open else ("Expired" if session.status == AttendanceSession.State.OPEN else session.get_status_display())
        session.present_count = session.records.filter(status__in=[AttendanceRecord.Status.PRESENT, AttendanceRecord.Status.LATE]).count()
        session.student_count = session.course.enrollments.count()
    correction_queue = CorrectionRequest.objects.filter(record__session__course__in=courses, status=CorrectionRequest.State.PENDING)
    pending_corrections = list(correction_queue.select_related("student", "record__session__course__subject")[:8])
    for correction in pending_corrections:
        correction.student_name = correction.student.get_full_name() or correction.student.username
        correction.course_name = correction.record.session.course.subject.name
        correction.date = correction.record.session.started_at
    today_slots = TimetableSlot.objects.filter(
        course__in=courses, day_of_week=today.weekday(), is_active=True, effective_from__lte=today,
    ).filter(Q(effective_until__isnull=True) | Q(effective_until__gte=today)).select_related("course__subject", "room")
    course_metrics = []
    for course in courses:
        summary = attendance_summary(AttendanceRecord.objects.filter(session__course=course, session__status__in=[AttendanceSession.State.CLOSED, AttendanceSession.State.EXPIRED]))
        course_metrics.append({"course_name": course.subject.name, "percentage": summary["percentage"]})
    student_count = Enrollment.objects.filter(course__in=courses).values("student_id").distinct().count()
    return render(request, "dashboards/teacher.html", {
        "today_sessions": sessions_today,
        "today_sessions_count": len(sessions_today),
        "today_slots": today_slots,
        "course_cards": courses.annotate(student_count=Count("enrollments")).prefetch_related("enrollments__student"),
        "pending_corrections": pending_corrections,
        "pending_correction_count": correction_queue.count(),
        "student_count": student_count,
        "course_count": courses.count(),
        "courses_count": courses.count(),
        "course_metrics": course_metrics,
    })


@role_required(User.Role.ADMIN)
def admin_dashboard(request):
    today = timezone.localdate()
    pending_leaves = list(LeaveRequest.objects.filter(status=LeaveRequest.State.PENDING).select_related("student", "course__subject")[:8])
    pending_corrections = list(CorrectionRequest.objects.filter(status=CorrectionRequest.State.PENDING).select_related("student", "record__session__course__subject")[:8])
    for leave in pending_leaves:
        leave.student_name = leave.student.get_full_name() or leave.student.username
        leave.course_name = leave.course.subject.name
    for correction in pending_corrections:
        correction.student_name = correction.student.get_full_name() or correction.student.username
    recent_sessions = list(AttendanceSession.objects.select_related("course__subject", "teacher").annotate(record_count=Count("records")).order_by("-started_at")[:8])
    for session in recent_sessions:
        session.course_name = session.course.subject.name
        session.teacher_name = session.teacher.get_full_name() or session.teacher.username
        session.date = session.started_at
        session.present_count = session.records.filter(status__in=[AttendanceRecord.Status.PRESENT, AttendanceRecord.Status.LATE]).count()
        session.student_count = session.course.enrollments.count()
        session.status_class = "success" if session.is_open else "secondary"
        session.status_label = "Open" if session.is_open else session.get_status_display()
    return render(request, "dashboards/admin.html", {
        "student_count": User.objects.filter(role=User.Role.STUDENT, is_active=True).count(),
        "teacher_count": User.objects.filter(role=User.Role.TEACHER, is_active=True).count(),
        "course_count": CourseOffering.objects.filter(is_active=True).count(),
        "pending_leave_count": LeaveRequest.objects.filter(status=LeaveRequest.State.PENDING).count(),
        "pending_correction_count": CorrectionRequest.objects.filter(status=CorrectionRequest.State.PENDING).count(),
        "pending_leaves": pending_leaves,
        "pending_corrections": pending_corrections,
        "sessions_today": AttendanceSession.objects.filter(started_at__date=today).count(),
        "recent_sessions": recent_sessions,
        "admin_count": User.objects.filter(role=User.Role.ADMIN, is_active=True).count(),
        "recent_audit": AuditEvent.objects.select_related("actor")[:8],
    })


@role_required(User.Role.STUDENT)
def attendance_history(request):
    records = AttendanceRecord.objects.filter(student=request.user).select_related("session__course__subject").prefetch_related("correction_requests")
    courses = CourseOffering.objects.filter(enrollments__student=request.user).select_related("subject").distinct()
    threshold = low_attendance_threshold()
    finalized = list(records.filter(session__status__in=[AttendanceSession.State.CLOSED, AttendanceSession.State.EXPIRED]))
    course_summaries = [
        {"course": course, **attendance_summary([item for item in finalized if item.session.course_id == course.pk], threshold=threshold)}
        for course in courses
    ]
    refresh_low_attendance_alerts(request.user, threshold=threshold)
    selected_course = request.GET.get("course", "")
    selected_status = request.GET.get("status", "")
    if selected_course.isdigit() and courses.filter(pk=selected_course).exists():
        records = records.filter(session__course_id=selected_course)
    else:
        selected_course = ""
    if selected_status in AttendanceRecord.Status.values:
        records = records.filter(status=selected_status)
    return _paginate(
        request,
        records,
        "attendance/history.html",
        "records",
        20,
        {
            "courses": courses,
            "selected_course": selected_course,
            "course_summaries": course_summaries,
            "overall": attendance_summary(finalized, threshold=threshold),
        },
    )


def _paginate(request, queryset, template, key, per_page=20, extra=None):
    page = Paginator(queryset, per_page).get_page(request.GET.get("page"))
    context = {key: page.object_list, "page_obj": page}
    if extra:
        context.update(extra)
    return render(request, template, context)


def _session_list_redirect(request):
    """Return to the overview page the action was started from."""
    page = request.POST.get("page", "")
    return redirect(reverse("attendance_session_list") + (f"?page={page}" if page.isdecimal() else ""))


@role_required(User.Role.TEACHER, User.Role.ADMIN)
def attendance_session_list(request):
    sessions = AttendanceSession.objects.select_related("course__subject", "teacher", "room").annotate(
        present_count=Count(
            "records",
            filter=Q(records__status__in=[AttendanceRecord.Status.PRESENT, AttendanceRecord.Status.LATE]),
            distinct=True,
        ),
        record_count=Count("records", distinct=True),
        student_count=Count("course__enrollments", distinct=True),
    ).order_by("-started_at")
    if request.user.role == User.Role.TEACHER and not request.user.is_superuser:
        sessions = sessions.filter(course__teacher=request.user)
    return _paginate(request, sessions, "attendance/session_list.html", "sessions")


@role_required(User.Role.TEACHER, User.Role.ADMIN)
def attendance_session_create(request):
    if request.method == "POST":
        form = AttendanceSessionForm(request.POST, user=request.user)
        if form.is_valid():
            course = form.cleaned_data["course"]
            if not is_course_teacher(request.user, course):
                raise PermissionDenied
            session = form.save(commit=False)
            session.teacher = course.teacher
            session.expires_at = timezone.now() + timedelta(minutes=form.cleaned_data["duration_minutes"])
            if session.timetable_slot and session.timetable_slot.course_id != course.pk:
                form.add_error("timetable_slot", "Choose a timetable slot for this course.")
            else:
                with transaction.atomic():
                    session.save()
                    AuditEvent.objects.create(actor=request.user, action="attendance.session_created", entity_type="AttendanceSession", entity_id=str(session.pk), metadata={"course_id": course.pk})
                messages.success(request, "Attendance session started.")
                return redirect("attendance_session_detail", session_id=session.pk)
    else:
        initial = {}
        slot_id, course_id = request.GET.get("slot", ""), request.GET.get("course", "")
        if slot_id.isdigit() and (slot := TimetableSlot.objects.filter(pk=slot_id).first()):
            initial = {"timetable_slot": slot.pk, "course": slot.course_id, "room": slot.room_id}
        elif course_id.isdigit():
            initial = {"course": course_id}
        form = AttendanceSessionForm(user=request.user, initial=initial)
    return render(request, "attendance/session_create.html", {"form": form})


@role_required(User.Role.TEACHER, User.Role.ADMIN)
def attendance_session_detail(request, session_id):
    session = get_object_or_404(AttendanceSession.objects.select_related("course__subject", "room"), pk=session_id)
    if not is_course_teacher(request.user, session.course):
        raise PermissionDenied
    url = checkin_url(request, session) if session.is_open else ""
    records = list(session.records.select_related("student").order_by("-submitted_at"))
    attended = [record for record in records if record.status in (AttendanceRecord.Status.PRESENT, AttendanceRecord.Status.LATE)]
    session.qr_code_url = qr_data_uri(url) if url else ""
    session.course_name = session.course.subject.name
    session.status_class = "success" if session.is_open else "secondary"
    session.status_label = "Open" if session.is_open else ("Expired" if session.status == AttendanceSession.State.OPEN else session.get_status_display())
    return render(request, "attendance/session_detail.html", {
        "session": session,
        "attended": attended,
        "not_attended": [record for record in records if record not in attended],
        "missing_students": User.objects.filter(enrollments__course=session.course).exclude(attendance_records__session=session).order_by("last_name", "first_name"),
        "manual_form": ManualAttendanceForm(session=session),
        "checkin_url": url,
        "local_only": urlsplit(url).hostname in {"localhost", "127.0.0.1", "::1"},
        "email_configured": email_configured(),
    })


@role_required(User.Role.TEACHER, User.Role.ADMIN)
@rate_limit(limit=5, period=60, key_prefix="qr-send")
@require_POST
def attendance_session_send(request, session_id):
    session = get_object_or_404(AttendanceSession.objects.select_related("course__subject", "room"), pk=session_id)
    if not is_course_teacher(request.user, session.course):
        raise PermissionDenied
    try:
        students, emailed = send_session_qr(session=session, actor=request.user, url=checkin_url(request, session))
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
    else:
        messages.success(request, f"QR code sent to the AttendEase dashboard of {students} student(s).")
        if not email_configured():
            messages.info(request, "No email was sent because email is not configured.")
        elif emailed < students:
            messages.warning(request, f"Only {emailed} of {students} emails could be sent.")
        else:
            messages.success(request, f"QR code emailed to {emailed} student(s).")
    return redirect("attendance_session_detail", session_id=session.pk)


@role_required(User.Role.TEACHER, User.Role.ADMIN)
@require_POST
def attendance_session_close(request, session_id):
    session = get_object_or_404(AttendanceSession.objects.select_related("course"), pk=session_id)
    if not is_course_teacher(request.user, session.course):
        raise PermissionDenied
    try:
        close_session(session, request.user)
        messages.success(request, "Session closed; students without a check-in were marked absent.")
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
    if "page" in request.POST:
        return _session_list_redirect(request)
    return redirect("attendance_session_detail", session_id=session.pk)


@role_required(User.Role.TEACHER, User.Role.ADMIN)
@require_POST
def attendance_session_delete(request, session_id):
    session = get_object_or_404(AttendanceSession.objects.select_related("course"), pk=session_id)
    if not is_course_teacher(request.user, session.course):
        raise PermissionDenied
    try:
        delete_session(session, request.user)
        messages.success(request, "Session deleted.")
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
    return _session_list_redirect(request)


@role_required(User.Role.TEACHER, User.Role.ADMIN)
@require_POST
def attendance_manual_entry(request, session_id):
    session = get_object_or_404(AttendanceSession.objects.select_related("course"), pk=session_id)
    if not is_course_teacher(request.user, session.course):
        raise PermissionDenied
    if not session.is_open:
        messages.error(request, "Manual attendance can only be recorded while the session is open. Use the correction workflow for later changes.")
        return redirect("attendance_session_detail", session_id=session.pk)
    form = ManualAttendanceForm(request.POST, session=session)
    if form.is_valid():
        student = form.cleaned_data["student"]
        try:
            with transaction.atomic():
                if AttendanceRecord.objects.select_for_update().filter(session=session, student=student).exists():
                    messages.error(request, "This student already has an attendance record. Submit a correction request for changes.")
                else:
                    record = AttendanceRecord.objects.create(
                        session=session,
                        student=student,
                        status=form.cleaned_data["status"],
                        source=AttendanceRecord.Source.MANUAL,
                        verification_note="Teacher-entered attendance.",
                    )
                    AuditEvent.objects.create(actor=request.user, action="attendance.manual_entry", entity_type="AttendanceRecord", entity_id=str(record.pk), metadata={"status": record.status})
                    messages.success(request, "Attendance recorded.")
        except IntegrityError:
            messages.error(request, "This student already has an attendance record. Submit a correction request for changes.")
    else:
        messages.error(request, "Choose an enrolled student and a valid status.")
    return redirect("attendance_session_detail", session_id=session.pk)


@role_required(User.Role.STUDENT)
@rate_limit(limit=12, period=60, key_prefix="qr-checkin")
def attendance_submit(request):
    token = request.POST.get("token", "") if request.method == "POST" else request.GET.get("token", "")
    try:
        session = verify_session_token(token)
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
        return redirect("student_dashboard")
    if request.method == "POST":
        form = AttendanceSubmitForm(request.POST)
        if form.is_valid():
            try:
                submit_attendance(
                    student=request.user,
                    token=token,
                    latitude=request.POST.get("latitude") or None,
                    longitude=request.POST.get("longitude") or None,
                )
                messages.success(request, f"Attendance recorded for {session.course.subject.name}.")
                return redirect("attendance_history")
            except ValidationError as exc:
                form.add_error(None, "; ".join(exc.messages))
    else:
        if AttendanceRecord.objects.filter(session=session, student=request.user).exists():
            messages.info(request, f"Your attendance for {session.course.subject.name} is already recorded.")
            return redirect("attendance_history")
        form = AttendanceSubmitForm(initial={"token": token})
    session.course_name = session.course.subject.name
    session.status_class = "success"
    session.status_label = "Open"
    return render(request, "attendance/submit.html", {"form": form, "session": session})


@role_required(User.Role.STUDENT, User.Role.TEACHER, User.Role.ADMIN)
def leave_list(request):
    if request.user.role == User.Role.STUDENT:
        requests = LeaveRequest.objects.filter(student=request.user)
    elif request.user.role == User.Role.TEACHER and not request.user.is_superuser:
        requests = LeaveRequest.objects.filter(course__teacher=request.user)
    else:
        requests = LeaveRequest.objects.all()
    requests = requests.select_related("course__subject", "reviewer", "student")
    if request.user.role != User.Role.STUDENT:
        requests = requests.filter(status=LeaveRequest.State.PENDING)
        requests = list(requests[:50])
        for item in requests:
            item.student_name = item.student.get_full_name() or item.student.username
            item.course_name = item.course.subject.name
            item.can_review = True
            item.status_label = item.get_status_display()
            item.status_class = "warning"
    else:
        requests = list(requests[:100])
        for item in requests:
            item.course_name = item.course.subject.name
            item.status_label = item.get_status_display()
            item.status_class = {"approved": "success", "rejected": "danger", "pending": "warning"}.get(item.status, "secondary")
    return _paginate(request, requests, "workflows/leave_list.html", "leave_requests", extra={"review_queue": False})


@role_required(User.Role.STUDENT)
def leave_create(request):
    form = LeaveRequestForm(request.POST or None, request.FILES or None, user=request.user)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            leave = form.save(commit=False)
            leave.student = request.user
            leave.save()
            AuditEvent.objects.create(actor=request.user, action="leave.submitted", entity_type="LeaveRequest", entity_id=str(leave.pk))
        messages.success(request, "Your leave request was submitted for review.")
        return redirect("leave_list")
    return render(request, "workflows/leave_form.html", {"form": form})


@role_required(User.Role.TEACHER, User.Role.ADMIN)
def leave_review(request, leave_id):
    leave = get_object_or_404(LeaveRequest.objects.select_related("course", "student"), pk=leave_id)
    if not is_course_teacher(request.user, leave.course):
        raise PermissionDenied
    form = ReviewNoteForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        decision = request.POST.get("decision")
        if decision not in {"approve", "reject"}:
            form.add_error(None, "Choose approve or decline.")
        else:
            try:
                decide_leave(leave_request=leave, reviewer=request.user, approve=decision == "approve", note=form.cleaned_data["reviewer_note"])
                messages.success(request, "Leave request decision recorded.")
                return redirect("leave_list")
            except ValidationError as exc:
                form.add_error(None, "; ".join(exc.messages))
    leave.student_name = leave.student.get_full_name() or leave.student.username
    leave.course_name = leave.course.subject.name
    return render(request, "workflows/leave_review.html", {"leave": leave, "form": form})


@login_required
def leave_evidence(request, leave_id):
    leave = get_object_or_404(LeaveRequest.objects.select_related("course"), pk=leave_id)
    if leave.student_id != request.user.pk and not is_course_teacher(request.user, leave.course):
        raise PermissionDenied
    if not leave.evidence or not leave.evidence.storage.exists(leave.evidence.name):
        raise Http404
    return FileResponse(leave.evidence.open("rb"), as_attachment=True)


@role_required(User.Role.STUDENT, User.Role.TEACHER, User.Role.ADMIN)
def correction_list(request):
    if request.user.role == User.Role.STUDENT:
        requests = CorrectionRequest.objects.filter(student=request.user)
    elif request.user.role == User.Role.TEACHER and not request.user.is_superuser:
        requests = CorrectionRequest.objects.filter(record__session__course__teacher=request.user, status=CorrectionRequest.State.PENDING)
    else:
        requests = CorrectionRequest.objects.filter(status=CorrectionRequest.State.PENDING)
    requests = list(requests.select_related("record__session__course__subject", "reviewer", "student").order_by("-created_at")[:100])
    for item in requests:
        item.student_name = item.student.get_full_name() or item.student.username
        item.course_name = item.record.session.course.subject.name
        item.date = item.record.session.started_at
        item.requested_status = item.get_requested_status_display()
        item.status_label = item.get_status_display()
        item.status_class = {"approved": "success", "rejected": "danger", "pending": "warning"}.get(item.status, "secondary")
        item.can_review = request.user.role != User.Role.STUDENT and item.status == CorrectionRequest.State.PENDING
    return _paginate(request, requests, "workflows/correction_list.html", "correction_requests", extra={"review_queue": False})


@role_required(User.Role.STUDENT)
def correction_create(request):
    form = CorrectionRequestForm(request.POST or None, user=request.user)
    if request.method == "POST" and form.is_valid():
        correction = form.save(commit=False)
        correction.student = request.user
        if correction.record.student_id != request.user.pk:
            raise PermissionDenied
        with transaction.atomic():
            AttendanceRecord.objects.select_for_update().get(pk=correction.record_id)
            if CorrectionRequest.objects.filter(student=request.user, record=correction.record, status=CorrectionRequest.State.PENDING).exists():
                form.add_error("record", "A request for this record is already under review.")
            else:
                correction.save()
                AuditEvent.objects.create(actor=request.user, action="attendance.correction_submitted", entity_type="CorrectionRequest", entity_id=str(correction.pk))
                messages.success(request, "Your correction request was submitted.")
                return redirect("correction_list")
    return render(request, "workflows/correction_form.html", {"form": form})


@role_required(User.Role.TEACHER, User.Role.ADMIN)
def correction_review(request, correction_id):
    correction = get_object_or_404(CorrectionRequest.objects.select_related("student", "record__session__course__subject", "record__session__course__teacher"), pk=correction_id)
    if not is_course_teacher(request.user, correction.record.session.course):
        raise PermissionDenied
    form = ReviewNoteForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        decision = request.POST.get("decision")
        if decision not in {"approve", "reject"}:
            form.add_error(None, "Choose approve or decline.")
        else:
            try:
                decide_correction(correction=correction, reviewer=request.user, approve=decision == "approve", note=form.cleaned_data["reviewer_note"])
                messages.success(request, "Correction decision recorded.")
                return redirect("correction_list")
            except ValidationError as exc:
                form.add_error(None, "; ".join(exc.messages))
    correction.student_name = correction.student.get_full_name() or correction.student.username
    correction.course_name = correction.record.session.course.subject.name
    correction.date = correction.record.session.started_at
    correction.current_status = correction.record.get_status_display()
    correction.requested_status = correction.get_requested_status_display()
    return render(request, "workflows/correction_review.html", {"correction": correction, "form": form})


@role_required(User.Role.STUDENT, User.Role.TEACHER, User.Role.ADMIN)
def report_list(request):
    jobs = ReportJob.objects.filter(owner=request.user).select_related("course__subject")
    jobs = list(jobs[:50])
    for job in jobs:
        job.download_url = reverse("report_download", args=[job.pk]) if job.file else ""
        job.scope = job.course.subject.name if job.course_id else "Authorized records"
        job.status_label = job.get_status_display()
        job.status_class = "success" if job.status == ReportJob.State.COMPLETE else "danger"
    return _paginate(request, jobs, "reports/list.html", "reports", extra={"reports": jobs})


@role_required(User.Role.STUDENT, User.Role.TEACHER, User.Role.ADMIN)
def report_create(request):
    form = ReportForm(request.POST or None, user=request.user)
    if request.method == "POST" and form.is_valid():
        course = form.cleaned_data["course"]
        if course and not (request.user.role == User.Role.ADMIN or request.user.is_superuser or (request.user.role == User.Role.TEACHER and course.teacher_id == request.user.pk) or (request.user.role == User.Role.STUDENT and Enrollment.objects.filter(course=course, student=request.user).exists())):
            raise PermissionDenied
        rows = list(get_report_rows(user=request.user, course=course, start_date=form.cleaned_data["start_date"], end_date=form.cleaned_data["end_date"]))
        file_format = form.cleaned_data["format"]
        report = ReportJob(owner=request.user, course=course, format=file_format, start_date=form.cleaned_data["start_date"], end_date=form.cleaned_data["end_date"])
        try:
            payload = build_excel(rows) if file_format == ReportJob.Format.XLSX else build_pdf(rows)
        except Exception:
            logger.exception("report_failed")
            report.status = ReportJob.State.FAILED
            with transaction.atomic():
                report.save()
                AuditEvent.objects.create(actor=request.user, action="report.failed", entity_type="ReportJob", entity_id=str(report.pk), metadata={"format": file_format})
            messages.error(request, "The report could not be generated. Please try again.")
            return redirect("report_list")
        if file_format == ReportJob.Format.XLSX:
            response = HttpResponse(payload.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            extension = "xlsx"
        else:
            response = HttpResponse(payload.getvalue(), content_type="application/pdf")
            extension = "pdf"
        with transaction.atomic():
            report.file.save(f"attendease-report-{timezone.now():%Y%m%d-%H%M%S}.{extension}", ContentFile(payload.getvalue()), save=False)
            report.save()
            AuditEvent.objects.create(actor=request.user, action="report.exported", entity_type="ReportJob", entity_id=str(report.pk), metadata={"format": file_format, "row_count": len(rows)})
        response["Content-Disposition"] = f'attachment; filename="attendease-attendance-{timezone.localdate().isoformat()}.{extension}"'
        return response
    return render(request, "reports/create.html", {"form": form})


@role_required(User.Role.STUDENT, User.Role.TEACHER, User.Role.ADMIN)
def report_download(request, report_id):
    report = get_object_or_404(ReportJob, pk=report_id, owner=request.user)
    if not report.file:
        raise PermissionDenied
    AuditEvent.objects.create(actor=request.user, action="report.downloaded", entity_type="ReportJob", entity_id=str(report.pk), metadata={"format": report.format})
    with report.file.open("rb") as saved_report:
        content = saved_report.read()
    response = HttpResponse(content, content_type="application/pdf" if report.format == ReportJob.Format.PDF else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="{report.file.name.rsplit("/", 1)[-1]}"'
    return response


@role_required(User.Role.STUDENT, User.Role.TEACHER, User.Role.ADMIN)
@rate_limit(limit=10, period=60, key_prefix="assistant")
@require_POST
def assistant_summary(request):
    from attendance.services.attendance import attendance_summary

    if request.user.role == User.Role.STUDENT:
        records = AttendanceRecord.objects.filter(student=request.user)
    elif request.user.role == User.Role.TEACHER and not request.user.is_superuser:
        records = AttendanceRecord.objects.filter(session__course__teacher=request.user, session__status__in=[AttendanceSession.State.CLOSED, AttendanceSession.State.EXPIRED])
    else:
        records = AttendanceRecord.objects.filter(session__status__in=[AttendanceSession.State.CLOSED, AttendanceSession.State.EXPIRED])
    summary = attendance_summary(records, threshold=low_attendance_threshold())
    result = get_ai_provider().summarize_attendance(user=request.user, summaries=summary)
    AIInteraction.objects.create(user=request.user, provider=result.provider, prompt_summary="Attendance summary request", response_summary=result.text[:4000])
    return JsonResponse({"available": result.available, "provider": result.provider, "summary": result.text})


@require_GET
def health(request):
    return JsonResponse({"status": "healthy", "service": "attendease", "time": timezone.now().isoformat()})


@require_GET
def readiness(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except DatabaseError:
        return JsonResponse({"status": "unhealthy", "database": "unavailable"}, status=503)
    return JsonResponse({"status": "ready", "database": "available"})
