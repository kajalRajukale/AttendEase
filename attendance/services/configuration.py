from django.conf import settings
from django.core.exceptions import ValidationError

from attendance.models import SystemSetting


def get_setting(key, default):
    value = SystemSetting.objects.filter(key=key).values_list("value", flat=True).first()
    return value if value is not None else default


def low_attendance_threshold():
    try:
        value = float(get_setting("low_attendance_threshold", settings.LOW_ATTENDANCE_THRESHOLD))
        if not 0 <= value <= 100:
            raise ValueError
        return value
    except (TypeError, ValueError, ValidationError):
        return settings.LOW_ATTENDANCE_THRESHOLD


def qr_ttl_seconds():
    try:
        value = int(get_setting("qr_ttl_seconds", settings.QR_SESSION_TTL_SECONDS))
        if not 60 <= value <= 1800:
            raise ValueError
        return value
    except (TypeError, ValueError, ValidationError):
        return settings.QR_SESSION_TTL_SECONDS


def gps_required_by_default():
    value = str(get_setting("gps_required", str(settings.ATTENDANCE_GPS_REQUIRED))).lower()
    return value in {"1", "true", "yes", "on"}


def parent_email_enabled():
    fallback = "true" if settings.PARENT_EMAIL_NOTIFICATIONS else "false"
    value = str(get_setting("parent_email_enabled", fallback)).lower()
    return value in {"1", "true", "yes", "on"}
