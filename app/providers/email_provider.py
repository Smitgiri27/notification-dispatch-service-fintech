"""Email notification providers (SMTP live adapter + clearly marked mock adapter)."""

from __future__ import annotations

from email.message import EmailMessage
import logging
import smtplib
import uuid

from app.providers.base import (
    NotificationProvider,
    PermanentProviderError,
    ProviderSendResult,
    TransientProviderError,
)
from app.utils.masking import mask_email

logger = logging.getLogger(__name__)


class MockEmailProvider(NotificationProvider):
    """Development/test email adapter. Does NOT send real external emails."""

    channel = "email"
    provider_name = "mock_email"
    is_simulated = True

    def send(
        self,
        *,
        recipient: str,
        message: str,
        subject: str | None = None,
        notification_id: int | None = None,
    ) -> ProviderSendResult:
        if not recipient or "@" not in recipient:
            raise PermanentProviderError("Invalid email recipient address.")
        msg_id = f"mock-email-{uuid.uuid4().hex[:16]}"
        logger.info(
            "[SIMULATED EMAIL] id=%s notification_id=%s to=%s subject=%r",
            msg_id,
            notification_id,
            mask_email(recipient),
            subject or "",
        )
        return ProviderSendResult(
            provider_name=self.provider_name,
            provider_message_id=msg_id,
            is_simulated=True,
            status="simulated_sent",
            detail="Simulated delivery by mock_email provider (no external email sent).",
        )


class SmtpEmailProvider(NotificationProvider):
    """Live SMTP email provider configured solely from environment variables."""

    channel = "email"
    provider_name = "smtp_email"
    is_simulated = False

    def __init__(
        self,
        *,
        host: str,
        port: int,
        username: str,
        password: str,
        from_email: str,
        use_tls: bool = True,
    ) -> None:
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.from_email = from_email
        self.use_tls = use_tls

    def send(
        self,
        *,
        recipient: str,
        message: str,
        subject: str | None = None,
        notification_id: int | None = None,
    ) -> ProviderSendResult:
        if not recipient or "@" not in recipient:
            raise PermanentProviderError("Invalid email recipient address.")
        if not self.host or not self.from_email:
            raise PermanentProviderError("SMTP provider is not fully configured.")

        email_msg = EmailMessage()
        email_msg["From"] = self.from_email
        email_msg["To"] = recipient
        email_msg["Subject"] = subject or "Notification"
        email_msg.set_content(message)
        generated_id = f"<{uuid.uuid4()}@micro-lending.local>"
        email_msg["Message-ID"] = generated_id

        try:
            with smtplib.SMTP(self.host, self.port, timeout=10) as server:
                if self.use_tls:
                    server.starttls()
                if self.username and self.password:
                    server.login(self.username, self.password)
                server.send_message(email_msg)
        except smtplib.SMTPAuthenticationError as exc:
            raise PermanentProviderError(f"SMTP authentication failed: {exc}") from exc
        except (smtplib.SMTPException, OSError, TimeoutError) as exc:
            raise TransientProviderError(f"SMTP delivery failed transiently: {exc}") from exc

        logger.info(
            "[SMTP EMAIL SENT] id=%s notification_id=%s to=%s",
            generated_id,
            notification_id,
            mask_email(recipient),
        )
        return ProviderSendResult(
            provider_name=self.provider_name,
            provider_message_id=generated_id,
            is_simulated=False,
            status="sent",
            detail="Delivered via SMTP server.",
        )
