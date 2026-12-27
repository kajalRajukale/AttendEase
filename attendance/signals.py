from django.contrib.auth.signals import user_logged_in, user_logged_out
from django.dispatch import receiver

from attendance.models import AuditEvent


def _audit(user, action):
    AuditEvent.objects.create(actor=user, action=action, entity_type="User", entity_id=str(user.pk))


@receiver(user_logged_in)
def audit_login(sender, user, **kwargs):
    _audit(user, "auth.login")


@receiver(user_logged_out)
def audit_logout(sender, user, **kwargs):
    if user:
        _audit(user, "auth.logout")
