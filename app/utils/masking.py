"""Privacy helpers for masking sensitive contact data in logs."""

from __future__ import annotations


def mask_email(email: str) -> str:
    """Mask an email address like ``r***@example.com`` for safe logging."""
    if not email or "@" not in email:
        return "***"
    local, domain = email.split("@", 1)
    if len(local) <= 1:
        masked_local = "*"
    else:
        masked_local = f"{local[0]}***"
    return f"{masked_local}@{domain}"


def mask_phone(phone: str) -> str:
    """Mask a phone number leaving only the last 4 digits visible."""
    cleaned = "".join(ch for ch in phone if ch.isdigit())
    if len(cleaned) <= 4:
        return "****"
    return f"***{cleaned[-4:]}"


def mask_recipient(channel: str, recipient: str) -> str:
    if channel == "email":
        return mask_email(recipient)
    return mask_phone(recipient)
