from dataclasses import dataclass
import json
import logging
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.mail import send_mail


logger = logging.getLogger("attendease.request")


@dataclass(frozen=True)
class AssistantResult:
    available: bool
    text: str
    provider: str


class AIProvider:
    def summarize_attendance(self, *, user, summaries):
        raise NotImplementedError


class UnconfiguredAIProvider(AIProvider):
    def __init__(self, provider="none"):
        self.provider = provider

    def summarize_attendance(self, *, user, summaries):
        return AssistantResult(
            available=False,
            provider=self.provider,
            text="The attendance assistant is not configured for this institution. Your attendance data remains available in the dashboard and reports.",
        )


class OpenAICompatibleAIProvider(AIProvider):
    """Optional OpenAI-compatible chat-completions adapter; sends aggregate metrics only."""

    def __init__(self, provider):
        self.provider = provider

    def summarize_attendance(self, *, user, summaries):
        body = json.dumps({
            "model": settings.AI_MODEL,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": "Explain attendance metrics in a concise, supportive, advisory tone. Never recommend disciplinary action."},
                {"role": "user", "content": f"Aggregate attendance metrics: {json.dumps(summaries, sort_keys=True)}"},
            ],
        }).encode("utf-8")
        request = Request(
            settings.AI_ENDPOINT,
            data=body,
            headers={"Authorization": f"Bearer {settings.AI_API_KEY}", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=8) as response:
                payload = json.loads(response.read(256_000))
            text = payload["choices"][0]["message"]["content"]
            return AssistantResult(available=True, provider=self.provider, text=str(text)[:4000])
        except Exception:
            return AssistantResult(
                available=False,
                provider=self.provider,
                text="The attendance assistant is temporarily unavailable. Review the attendance totals shown in your dashboard.",
            )


def get_ai_provider():
    from attendance.services.configuration import ai_provider_name

    provider = ai_provider_name()
    if provider == "openai-compatible" and settings.AI_API_KEY and settings.AI_ENDPOINT:
        return OpenAICompatibleAIProvider(provider)
    return UnconfiguredAIProvider(provider)


def send_parent_notification(student, subject, message):
    from attendance.services.configuration import parent_email_enabled

    if not parent_email_enabled() or not student.parent_email:
        return False
    if settings.EMAIL_BACKEND != "django.core.mail.backends.smtp.EmailBackend" or not settings.EMAIL_HOST:
        return False
    try:
        return bool(send_mail(subject, message, settings.DEFAULT_FROM_EMAIL, [student.parent_email]))
    except Exception:  # A notification must never block attendance.
        logger.warning("parent_email_failed")
        return False
