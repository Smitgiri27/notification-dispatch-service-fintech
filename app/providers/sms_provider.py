"""SMS notification providers (HTTP REST live adapter + clearly marked mock adapter)."""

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


class MockSmsProvider(NotificationProvider):
    """Development/test SMS adapter. Does NOT send real external SMS messages."""

    channel = "sms"
    provider_name = "mock_sms"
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
            raise PermanentProviderError("Invalid SMS recipient phone number.")
        msg_id = f"mock-sms-{uuid.uuid4().hex[:16]}"
        logger.info(
            "[SIMULATED SMS] id=%s notification_id=%s to=%s length=%d",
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
            detail="Simulated delivery by mock_sms provider (no external SMS sent).",
        )


class HttpSmsProvider(NotificationProvider):
    """Generic HTTP SMS gateway adapter configured solely via environment variables."""

    channel = "sms"
    provider_name = "http_sms"
    is_simulated = False

    def __init__(self, *, api_url: str, api_key: str, sender_id: str) -> None:
        self.api_url = api_url
        self.api_key = api_key
        self.sender_id = sender_id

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
            raise PermanentProviderError("Invalid SMS recipient phone number.")
        if not self.api_url or not self.api_key:
            raise PermanentProviderError("SMS provider credentials are not configured.")

        try:
            with httpx.Client(timeout=10.0) as client:
                response = client.post(
                    self.api_url,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    json={
                        "to": recipient,
                        "from": self.sender_id or None,
                        "message": message,
                    },
                )
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise TransientProviderError(f"SMS gateway network error: {exc}") from exc

        if response.status_code in (429,) or response.status_code >= 500:
            raise TransientProviderError(f"SMS gateway returned HTTP {response.status_code}.")
        if response.status_code >= 400:
            raise PermanentProviderError(f"SMS gateway rejected request with HTTP {response.status_code}.")

        data = response.json() if response.content else {}
        msg_id = str(data.get("message_id") or data.get("id") or f"sms-{uuid.uuid4().hex[:16]}")
        logger.info(
            "[HTTP SMS SENT] id=%s notification_id=%s to=%s",
            msg_id,
            notification_id,
            mask_phone(recipient),
        )
        return ProviderSendResult(
            provider_name=self.provider_name,
            provider_message_id=msg_id,
            is_simulated=False,
            status="sent",
            detail="Delivered via HTTP SMS provider.",
        )
