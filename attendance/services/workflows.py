from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from attendance.models import AttendanceRecord, AuditEvent, CorrectionRequest, LeaveRequest
from attendance.services.attendance import refresh_low_attendance_alerts


@transaction.atomic
def decide_leave(*, leave_request, reviewer, approve, note=""):
    request = LeaveRequest.objects.select_for_update().get(pk=leave_request.pk)
    if request.status != LeaveRequest.State.PENDING:
        raise ValidationError("This leave request has already been decided.")
    request.status = LeaveRequest.State.APPROVED if approve else LeaveRequest.State.REJECTED
    request.reviewer = reviewer
    request.reviewer_note = note
    request.decided_at = timezone.now()
    request.save(update_fields=["status", "reviewer", "reviewer_note", "decided_at"])
    AuditEvent.objects.create(
        actor=reviewer,
        action="leave.approved" if approve else "leave.rejected",
        entity_type="LeaveRequest",
        entity_id=str(request.pk),
        metadata={"student_id": str(request.student_id), "course_id": request.course_id},
    )
    if approve:
        affected = AttendanceRecord.objects.select_for_update().filter(
            student=request.student,
            session__course=request.course,
            session__started_at__date__gte=request.start_date,
            session__started_at__date__lte=request.end_date,
        ).exclude(status=AttendanceRecord.Status.EXCUSED)
        for record in affected:
            before = record.status
            record.status = AttendanceRecord.Status.EXCUSED
            record.source = AttendanceRecord.Source.LEAVE
            record.verification_note = "Excused by approved leave."
            record.save(update_fields=["status", "source", "verification_note"])
            AuditEvent.objects.create(
                actor=reviewer,
                action="attendance.excused_by_leave",
                entity_type="AttendanceRecord",
                entity_id=str(record.pk),
                metadata={"before": before, "after": record.status, "leave_request_id": request.pk},
            )
    return request


@transaction.atomic
def decide_correction(*, correction, reviewer, approve, note=""):
    request = CorrectionRequest.objects.select_for_update().select_related("record", "student").get(pk=correction.pk)
    if request.status != CorrectionRequest.State.PENDING:
        raise ValidationError("This correction request has already been decided.")
    previous_status = request.record.status
    if approve:
        record = AttendanceRecord.objects.select_for_update().get(pk=request.record_id)
        record.status = request.requested_status
        record.source = AttendanceRecord.Source.CORRECTION
        record.save(update_fields=["status", "source"])
    request.status = CorrectionRequest.State.APPROVED if approve else CorrectionRequest.State.REJECTED
    request.reviewer = reviewer
    request.reviewer_note = note
    request.decided_at = timezone.now()
    request.save(update_fields=["status", "reviewer", "reviewer_note", "decided_at"])
    AuditEvent.objects.create(
        actor=reviewer,
        action="attendance.correction_approved" if approve else "attendance.correction_rejected",
        entity_type="CorrectionRequest",
        entity_id=str(request.pk),
        metadata={"record_id": str(request.record_id), "before": previous_status, "after": request.requested_status if approve else previous_status},
    )
    if approve:
        refresh_low_attendance_alerts(request.student)
    return request
