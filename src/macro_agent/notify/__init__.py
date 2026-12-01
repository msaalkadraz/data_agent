"""Multi-channel notification engine and real-time GUI SSE hub."""

from .channels import (
    EventHub,
    send_os_desktop_notification,
    send_smtp_email,
    send_telegram_notification,
    send_webhook_notification,
)
from .dispatcher import NotificationDispatcher, is_within_quiet_hours

__all__ = [
    "EventHub",
    "NotificationDispatcher",
    "is_within_quiet_hours",
    "send_os_desktop_notification",
    "send_smtp_email",
    "send_telegram_notification",
    "send_webhook_notification",
]
