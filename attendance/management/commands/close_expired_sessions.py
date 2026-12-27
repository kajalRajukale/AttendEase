from django.core.management.base import BaseCommand
from django.utils import timezone

from attendance.models import AttendanceSession
from attendance.services.attendance import expire_session


class Command(BaseCommand):
    help = "Expire open attendance sessions and mark non-check-ins absent."

    def handle(self, *args, **options):
        overdue = AttendanceSession.objects.filter(status=AttendanceSession.State.OPEN, expires_at__lte=timezone.now())
        count = sum(expire_session(pk) for pk in list(overdue.values_list("pk", flat=True)))
        self.stdout.write(self.style.SUCCESS(f"Expired {count} attendance session(s)."))
