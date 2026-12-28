from django.apps import AppConfig


class AttendanceConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "attendance"
    verbose_name = "AttendEase"

    def ready(self):
        from attendance import signals  # noqa: F401
