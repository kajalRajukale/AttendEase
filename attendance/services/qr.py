from django.core import signing
from django.core.exceptions import ValidationError
from django.utils import timezone

from attendance.models import AttendanceSession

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
