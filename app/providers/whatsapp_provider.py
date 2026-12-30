"""WhatsApp notification providers (HTTP live adapter + clearly marked mock adapter)."""

from __future__ import annotations

import logging
import uuid

import httpx

from app.providers.base import (
    NotificationProvider,
    PermanentProviderError,
    ProviderSendResult,
    TransientProviderError,
)
from app.utils.masking import mask_phone

logger = logging.getLogger(__name__)


class MockWhatsAppProvider(NotificationProvider):
    """Development/test WhatsApp adapter. Does NOT send real external WhatsApp messages."""

    channel = "whatsapp"
    provider_name = "mock_whatsapp"
    is_simulated = True

    def send(
        self,
        *,
        recipient: str,
        message: str,
        subject: str | None = None,
        notification_id: int | None = None,
    ) -> ProviderSendResult:
        digits = "".join(ch for ch in recipient if ch.isdigit())
        if len(digits) < 7:
            raise PermanentProviderError("Invalid WhatsApp recipient phone number.")
        msg_id = f"mock-wa-{uuid.uuid4().hex[:16]}"
        logger.info(
            "[SIMULATED WHATSAPP] id=%s notification_id=%s to=%s length=%d",
            msg_id,
            notification_id,
            mask_phone(recipient),
            len(message),
        )
        return ProviderSendResult(
            provider_name=self.provider_name,
            provider_message_id=msg_id,
            is_simulated=True,
            status="simulated_sent",
            detail="Simulated delivery by mock_whatsapp provider (no external WhatsApp message sent).",
        )


class HttpWhatsAppProvider(NotificationProvider):
    """Generic HTTP/Cloud API WhatsApp adapter configured via environment variables."""

    channel = "whatsapp"
    provider_name = "http_whatsapp"
    is_simulated = False

    def __init__(self, *, api_url: str, api_token: str, phone_number_id: str) -> None:
        self.api_url = api_url
        self.api_token = api_token
        self.phone_number_id = phone_number_id

    def send(
        self,
        *,
        recipient: str,
        message: str,
        subject: str | None = None,
        notification_id: int | None = None,
    ) -> ProviderSendResult:
        digits = "".join(ch for ch in recipient if ch.isdigit())
        if len(digits) < 7:
            raise PermanentProviderError("Invalid WhatsApp recipient phone number.")
        if not self.api_url or not self.api_token:
            raise PermanentProviderError("WhatsApp provider credentials are not configured.")

        try:
            with httpx.Client(timeout=10.0) as client:
                response = client.post(
                    self.api_url,
                    headers={"Authorization": f"Bearer {self.api_token}"},
                    json={
                        "messaging_product": "whatsapp",
                        "to": recipient,
                        "type": "text",
                        "text": {"body": message},
                        "phone_number_id": self.phone_number_id or None,
                    },
                )
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise TransientProviderError(f"WhatsApp API network error: {exc}") from exc

        if response.status_code in (429,) or response.status_code >= 500:
            raise TransientProviderError(f"WhatsApp API returned HTTP {response.status_code}.")
        if response.status_code >= 400:
            raise PermanentProviderError(f"WhatsApp API rejected request with HTTP {response.status_code}.")

        data = response.json() if response.content else {}
        messages = data.get("messages") or []
        first_id = messages[0].get("id") if isinstance(messages, list) and messages and isinstance(messages[0], dict) else None
        msg_id = str(first_id or data.get("message_id") or data.get("id") or f"wa-{uuid.uuid4().hex[:16]}")
        logger.info(
            "[HTTP WHATSAPP SENT] id=%s notification_id=%s to=%s",
            msg_id,
            notification_id,
            mask_phone(recipient),
        )
        return ProviderSendResult(
            provider_name=self.provider_name,
            provider_message_id=msg_id,
            is_simulated=False,
            status="sent",
            detail="Delivered via HTTP WhatsApp provider.",
        )
