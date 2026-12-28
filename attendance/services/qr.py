import base64
import logging
from email.mime.image import MIMEImage
from io import BytesIO
from smtplib import SMTPException

import qrcode
from django.conf import settings
from django.core import signing
from django.core.exceptions import ValidationError
from django.core.mail import EmailMultiAlternatives, get_connection
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from attendance.models import AttendanceSession, AuditEvent, User

logger = logging.getLogger("attendease.request")

QR_SALT = "attendease.attendance-session.v1"


def create_session_token(session):
    return signing.dumps(
        {"session": str(session.pk), "nonce": str(session.nonce), "expires": int(session.expires_at.timestamp())},
        salt=QR_SALT,
        compress=True,
    )


def verify_session_token(token):
    try:
        data = signing.loads(token, salt=QR_SALT, max_age=60 * 60)
        session = AttendanceSession.objects.select_related("course", "room").get(pk=data["session"])
    except (signing.BadSignature, signing.SignatureExpired, KeyError, AttendanceSession.DoesNotExist, TypeError, ValueError) as exc:
        raise ValidationError("The QR code is invalid or has expired.") from exc
    if data.get("nonce") != str(session.nonce):
        raise ValidationError("The QR code does not match this session.")
    if int(data.get("expires", 0)) != int(session.expires_at.timestamp()) or session.expires_at <= timezone.now():
        raise ValidationError("The QR code is invalid or has expired.")
    if not session.is_open:
        raise ValidationError("This attendance session is no longer open.")
    return session


def checkin_url(request, session):
    """Absolute check-in link. PUBLIC_BASE_URL wins because phones cannot open the teacher's localhost."""
    path = f"{reverse('attendance_submit')}?token={create_session_token(session)}"
    return settings.PUBLIC_BASE_URL + path if settings.PUBLIC_BASE_URL else request.build_absolute_uri(path)


def qr_png(url):
    output = BytesIO()
    qrcode.make(url).save(output, format="PNG")
    return output.getvalue()


def qr_data_uri(url):
    return "data:image/png;base64," + base64.b64encode(qr_png(url)).decode("ascii")


def email_configured():
    if settings.EMAIL_BACKEND.endswith("console.EmailBackend"):
        return False
    return bool(settings.EMAIL_HOST) or not settings.EMAIL_BACKEND.endswith("smtp.EmailBackend")


def send_session_qr(*, session, actor, url):
    """Publish the QR on the dashboards of enrolled students and email it when email is configured.

    Returns (students, emailed). Students who already have a record are skipped.
    """
    if not session.is_open:
        raise ValidationError("This attendance session is closed or expired.")
    students = list(
        User.objects.filter(enrollments__course=session.course, is_active=True).exclude(attendance_records__session=session)
    )
    if not students:
        raise ValidationError("There are no students left to send the QR code to.")
    session.qr_sent_at = timezone.now()
    session.save(update_fields=["qr_sent_at"])
    emailed = _email_qr(session, students, url) if email_configured() else 0
    AuditEvent.objects.create(
        actor=actor,
        action="attendance.qr_sent",
        entity_type="AttendanceSession",
        entity_id=str(session.pk),
        metadata={"students": len(students), "emailed": emailed},
    )
    return len(students), emailed


def _email_qr(session, students, url):
    # ponytail: sent inside the request; move to a task queue if classes reach several hundred students
    image = qr_png(url)
    connection = get_connection()
    sent = 0
    try:
        connection.open()
        for student in students:
            if not student.email:
                continue
            context = {"student": student, "session": session, "url": url}
            message = EmailMultiAlternatives(
                f"Check in: {session.course.subject.name}",
                render_to_string("attendance/qr_email.txt", context),
                to=[student.email],
                connection=connection,
            )
            message.attach_alternative(render_to_string("attendance/qr_email.html", context), "text/html")
            message.mixed_subtype = "related"
            inline = MIMEImage(image, "png")
            inline.add_header("Content-ID", "<qr>")
            inline.add_header("Content-Disposition", "inline", filename="attendance-qr.png")
            message.attach(inline)
            try:
                sent += message.send()
            except SMTPException:
                logger.warning("qr_email_failed")
    except (SMTPException, OSError):
        logger.warning("qr_email_connection_failed")
    finally:
        connection.close()
    return sent
