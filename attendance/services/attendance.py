from math import asin, cos, radians, sin, sqrt

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from attendance.models import (
    Alert,
    AttendanceRecord,
    AttendanceSession,
    AuditEvent,
    Enrollment,
    LeaveRequest,
    User,
)
from attendance.services.qr import verify_session_token


def attendance_summary(records, scheduled_total=None, threshold=75):
    """Return a consistent attendance numerator, denominator, percentage and risk flag."""
    statuses = [record.status if hasattr(record, "status") else str(record) for record in records]
    attended = sum(status in {AttendanceRecord.Status.PRESENT, AttendanceRecord.Status.LATE} for status in statuses)
    if scheduled_total is None:
        total = sum(status != AttendanceRecord.Status.EXCUSED for status in statuses)
    else:
        total = max(0, scheduled_total - statuses.count(AttendanceRecord.Status.EXCUSED))
    percentage = round(attended * 100 / total, 1) if total else 0.0
    return {
        "attended": attended,
        "total": total,
        "percentage": percentage,
        "at_risk": total > 0 and percentage < float(threshold),
    }


def distance_meters(lat1, lon1, lat2, lon2):
    earth_radius = 6_371_000
    lat1, lon1, lat2, lon2 = map(radians, (float(lat1), float(lon1), float(lat2), float(lon2)))
    delta_lat = lat2 - lat1
    delta_lon = lon2 - lon1
    a = sin(delta_lat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(delta_lon / 2) ** 2
    return earth_radius * 2 * asin(sqrt(a))


def verify_location(room, latitude, longitude):
    if latitude is None or longitude is None:
        raise ValidationError("Location is required for this session.")
    try:
        lat, lon = float(latitude), float(longitude)
    except (TypeError, ValueError) as exc:
        raise ValidationError("Location coordinates are invalid.") from exc
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValidationError("Location coordinates are outside valid bounds.")
    if room.latitude is None or room.longitude is None:
        raise ValidationError("This room does not have a configured location.")
    distance = distance_meters(room.latitude, room.longitude, lat, lon)
    if distance > room.radius_meters:
        raise ValidationError("You are outside the allowed attendance area.")
    return True


def submit_attendance(*, student, token, latitude=None, longitude=None):
    if student.role != User.Role.STUDENT:
        raise ValidationError("Only student accounts can submit attendance.")
    session = verify_session_token(token)
    if not session.is_open:
        raise ValidationError("This attendance session is closed or expired.")
    if not Enrollment.objects.filter(course=session.course, student=student).exists():
        raise ValidationError("You are not enrolled in this course.")
    location_verified = False
    if session.requires_location:
        location_verified = verify_location(session.room, latitude, longitude)
    elif latitude is not None and longitude is not None and session.room.latitude is not None:
        location_verified = verify_location(session.room, latitude, longitude)
    try:
        with transaction.atomic():
            record = AttendanceRecord.objects.create(
                session=session,
                student=student,
                status=AttendanceRecord.Status.PRESENT,
                source=AttendanceRecord.Source.QR,
                latitude=latitude,
                longitude=longitude,
                location_verified=location_verified,
                verification_note="QR and location verified" if location_verified else "QR verified",
            )
            AuditEvent.objects.create(
                actor=student,
                action="attendance.submitted",
                entity_type="AttendanceRecord",
                entity_id=str(record.pk),
                metadata={"source": "qr", "location_verified": location_verified},
            )
            return record
    except IntegrityError as exc:
        raise ValidationError("Attendance has already been submitted for this session.") from exc


def close_session(session, actor):
    if not (actor.is_superuser or actor.role == User.Role.ADMIN or session.teacher_id == actor.pk):
        raise ValidationError("You are not allowed to close this session.")
    if session.status == AttendanceSession.State.CLOSED:
        return session
    with transaction.atomic():
        locked = AttendanceSession.objects.select_for_update().get(pk=session.pk)
        locked.status = AttendanceSession.State.CLOSED
        locked.closed_at = timezone.now()
        locked.save(update_fields=["status", "closed_at"])
        enrolled = Enrollment.objects.filter(course=locked.course).values_list("student_id", flat=True)
        session_date = timezone.localtime(locked.started_at).date()
        for student_id in enrolled:
            on_leave = LeaveRequest.objects.filter(
                student_id=student_id,
                course=locked.course,
                status=LeaveRequest.State.APPROVED,
                start_date__lte=session_date,
                end_date__gte=session_date,
            ).exists()
            AttendanceRecord.objects.get_or_create(
                session=locked,
                student_id=student_id,
                defaults={
                    "status": AttendanceRecord.Status.EXCUSED if on_leave else AttendanceRecord.Status.ABSENT,
                    "source": AttendanceRecord.Source.LEAVE if on_leave else AttendanceRecord.Source.MANUAL,
                    "verification_note": "Excused by approved leave." if on_leave else "Automatically marked absent when session closed.",
                },
            )
        AuditEvent.objects.create(actor=actor, action="attendance.session_closed", entity_type="AttendanceSession", entity_id=str(locked.pk))
    return locked


def refresh_low_attendance_alerts(student, threshold=None):
    from attendance.models import CourseOffering
    from attendance.services.configuration import low_attendance_threshold
    from attendance.services.integrations import send_parent_notification

    if threshold is None:
        threshold = low_attendance_threshold()
    created = []
    courses = CourseOffering.objects.filter(enrollments__student=student, is_active=True).distinct()
    for course in courses:
        records = AttendanceRecord.objects.filter(
            student=student,
            session__course=course,
            session__status__in=[AttendanceSession.State.CLOSED, AttendanceSession.State.EXPIRED],
        )
        summary = attendance_summary(records, threshold=threshold)
        if summary["total"] and summary["at_risk"]:
            alert, was_created = Alert.objects.get_or_create(
                student=student,
                course=course,
                kind=Alert.Kind.LOW_ATTENDANCE,
                defaults={
                    "threshold": threshold,
                    "message": f"Attendance in {course.subject.name} is {summary['percentage']}%, below the {threshold}% threshold.",
                },
            )
            if was_created:
                created.append(alert)
                if send_parent_notification(
                    student,
                    "AttendEase attendance alert",
                    alert.message + " Please contact the course instructor if you need support.",
                ):
                    alert.delivered_at = timezone.now()
                    alert.save(update_fields=["delivered_at"])
    return created
