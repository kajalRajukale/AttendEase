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
        if not 60 <= value <= 3600:
            raise ValueError
        return value
    except (TypeError, ValueError, ValidationError):
        return settings.QR_SESSION_TTL_SECONDS


def _boolean_setting(key, default):
    value = str(get_setting(key, default)).strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    return default


def gps_required_by_default():
    return _boolean_setting("gps_required", settings.ATTENDANCE_GPS_REQUIRED)


def parent_email_enabled():
    return _boolean_setting("parent_email_enabled", settings.PARENT_EMAIL_NOTIFICATIONS)


def ai_provider_name():
    value = str(get_setting("ai_provider", settings.AI_PROVIDER)).strip().lower()
    return value if value in {"none", "openai-compatible"} else settings.AI_PROVIDER
