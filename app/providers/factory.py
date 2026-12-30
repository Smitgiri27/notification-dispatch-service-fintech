"""Provider factory returning live or mock adapters based on environment config."""

from __future__ import annotations

from app.config import get_settings
from app.providers.base import NotificationProvider, PermanentProviderError
from app.providers.email_provider import MockEmailProvider, SmtpEmailProvider
from app.providers.sms_provider import HttpSmsProvider, MockSmsProvider
from app.providers.whatsapp_provider import HttpWhatsAppProvider, MockWhatsAppProvider


def get_provider(channel: str) -> NotificationProvider:
    """Resolve the configured adapter for ``email``, ``sms``, or ``whatsapp``.

    Falls back to clearly labeled mock adapters whenever
    ``NOTIFICATION_PROVIDER_MODE != 'live'`` or credentials are absent.
    """
    settings = get_settings()
    live = settings.notification_provider_mode.strip().lower() == "live"

    if channel == "email":
        if live and settings.smtp_host and settings.smtp_from_email:
            return SmtpEmailProvider(
                host=settings.smtp_host,
                port=settings.smtp_port,
                username=settings.smtp_username,
                password=settings.smtp_password,
                from_email=settings.smtp_from_email,
                use_tls=settings.smtp_use_tls,
            )
        return MockEmailProvider()

    if channel == "sms":
        if live and settings.sms_provider_api_url and settings.sms_provider_api_key:
            return HttpSmsProvider(
                api_url=settings.sms_provider_api_url,
                api_key=settings.sms_provider_api_key,
                sender_id=settings.sms_sender_id,
            )
        return MockSmsProvider()

    if channel == "whatsapp":
        if live and settings.whatsapp_provider_api_url and settings.whatsapp_provider_api_token:
            return HttpWhatsAppProvider(
                api_url=settings.whatsapp_provider_api_url,
                api_token=settings.whatsapp_provider_api_token,
                phone_number_id=settings.whatsapp_phone_number_id,
            )
        return MockWhatsAppProvider()

    raise PermanentProviderError(f"Unsupported notification channel '{channel}'.")


def get_provider_status_summary() -> dict[str, dict[str, object]]:
    """Return non-sensitive metadata describing active provider mode per channel."""
    summary: dict[str, dict[str, object]] = {}
    for channel in ("email", "sms", "whatsapp"):
        adapter = get_provider(channel)
        summary[channel] = {
            "provider_name": adapter.provider_name,
            "mode": "mock" if adapter.is_simulated else "live",
            "is_simulated": adapter.is_simulated,
        }
    return summary
