from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from attendance.models import AttendanceRecord, AttendanceSession, AuditEvent, Enrollment, LeaveRequest


class Command(BaseCommand):
    help = "Expire open attendance sessions and mark non-check-ins absent."

    def handle(self, *args, **options):
        expired = AttendanceSession.objects.filter(status=AttendanceSession.State.OPEN, expires_at__lte=timezone.now()).select_related("course")
        count = 0
        for session in expired.iterator():
            with transaction.atomic():
                locked = AttendanceSession.objects.select_for_update().get(pk=session.pk)
                if locked.status != AttendanceSession.State.OPEN or locked.expires_at > timezone.now():
                    continue
                enrolled_ids = Enrollment.objects.filter(course=locked.course).values_list("student_id", flat=True)
                session_date = timezone.localtime(locked.started_at).date()
                for student_id in enrolled_ids:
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
                            "verification_note": "Excused by approved leave." if on_leave else "Automatically marked absent when the QR session expired.",
                        },
                    )
                locked.status = AttendanceSession.State.EXPIRED
                locked.closed_at = timezone.now()
                locked.save(update_fields=["status", "closed_at"])
                AuditEvent.objects.create(
                    actor=None,
                    action="attendance.session_expired",
                    entity_type="AttendanceSession",
                    entity_id=str(locked.pk),
                )
                count += 1
        self.stdout.write(self.style.SUCCESS(f"Expired {count} attendance session(s)."))
