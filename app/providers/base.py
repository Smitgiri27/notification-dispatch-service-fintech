"""Abstract interfaces and result types for notification delivery providers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


class ProviderError(Exception):
    """Base error raised by notification providers."""


class TransientProviderError(ProviderError):
    """Temporary error (network timeout, HTTP 5xx, rate limit) that should be retried."""


class PermanentProviderError(ProviderError):
    """Permanent error (invalid recipient, bad credentials) that should NOT be retried."""


@dataclass(frozen=True)
class ProviderSendResult:
    """Result returned by a notification provider adapter."""

    provider_name: str
    provider_message_id: str
    is_simulated: bool
    status: str  # "simulated_sent" for mock providers, "sent" for live providers
    detail: str = ""


class NotificationProvider(ABC):
    """Base interface implemented by Email, SMS, and WhatsApp provider adapters."""

    channel: str
    provider_name: str
    is_simulated: bool

    @abstractmethod
    def send(
        self,
        *,
        recipient: str,
        message: str,
        subject: str | None = None,
        notification_id: int | None = None,
    ) -> ProviderSendResult:
        """Deliver a notification and return a structured ``ProviderSendResult``."""
