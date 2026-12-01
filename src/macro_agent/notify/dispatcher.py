"""Notification dispatcher handling quiet hours, DB audit, SSE push, and external channels."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from macro_agent.connectors.db import StateDB
from macro_agent.llm.secrets import SecretStore
from macro_agent.profiles.schema import CompanyProfile

from .channels import (
    EventHub,
    send_os_desktop_notification,
    send_smtp_email,
    send_telegram_notification,
    send_webhook_notification,
)


def is_within_quiet_hours(start_hhmm: str | None, end_hhmm: str | None, now: datetime | None = None) -> bool:
    if not start_hhmm or not end_hhmm:
        return False
    try:
        sh, sm = (int(x) for x in start_hhmm.strip().split(":"))
        eh, em = (int(x) for x in end_hhmm.strip().split(":"))
    except Exception:
        return False

    current = now or datetime.now()
    cur_min = current.hour * 60 + current.minute
    start_min = sh * 60 + sm
    end_min = eh * 60 + em

    if start_min == end_min:
        return False
    if start_min < end_min:
        return start_min <= cur_min < end_min
    return cur_min >= start_min or cur_min < end_min


class NotificationDispatcher:
    """Routes discovered financial alerts across in-app GUI, Desktop OS, Email, Webhook, and Telegram."""

    def __init__(self, db: StateDB, secrets: SecretStore, event_hub: EventHub | None = None) -> None:
        self.db = db
        self.secrets = secrets
        self.event_hub = event_hub or EventHub()

    def get_channel_config(self, company_id: str) -> dict[str, Any]:
        cfg = self.db.get_setting(company_id, "notify_channels", {}) or {}
        return {
            "in_app": bool(cfg.get("in_app", True)),
            "desktop": bool(cfg.get("desktop", False)),
            "email_enabled": bool(cfg.get("email_enabled", False)),
            "smtp_host": str(cfg.get("smtp_host", "")),
            "smtp_port": int(cfg.get("smtp_port", 587) or 587),
            "smtp_user": str(cfg.get("smtp_user", "")),
            "email_to": str(cfg.get("email_to", "")),
            "webhook_enabled": bool(cfg.get("webhook_enabled", False)),
            "telegram_enabled": bool(cfg.get("telegram_enabled", False)),
            "telegram_chat_id": str(cfg.get("telegram_chat_id", "")),
        }

    def _dispatch_external_channels(
        self,
        *,
        profile: CompanyProfile,
        cfg: dict[str, Any],
        title: str,
        message: str,
        url: str = "",
        item_id: int | None = None,
    ) -> list[dict[str, Any]]:
        outcomes: list[dict[str, Any]] = []
        if cfg["desktop"]:
            res = send_os_desktop_notification(title, message)
            self.db.add_notification(
                company_id=profile.company_id,
                item_id=item_id,
                channel="desktop",
                title=title,
                message=message,
                status="sent" if res.get("ok") else f"error:{res.get('detail','')}",
            )
            outcomes.append(res)

        if cfg["webhook_enabled"]:
            webhook_url = self.secrets.get_secret(profile.company_id, "notify_webhook_url")
            if webhook_url:
                try:
                    res = send_webhook_notification(webhook_url, title, message, url=url)
                    status = "sent"
                except Exception as exc:
                    res = {"ok": False, "channel": "webhook", "detail": str(exc)}
                    status = f"error:{exc}"
                self.db.add_notification(
                    company_id=profile.company_id,
                    item_id=item_id,
                    channel="webhook",
                    title=title,
                    message=message,
                    status=status,
                )
                outcomes.append(res)

        if cfg["telegram_enabled"] and cfg["telegram_chat_id"]:
            bot_token = self.secrets.get_secret(profile.company_id, "notify_telegram_token")
            if bot_token:
                try:
                    res = send_telegram_notification(bot_token, cfg["telegram_chat_id"], title, message, url=url)
                    status = "sent"
                except Exception as exc:
                    res = {"ok": False, "channel": "telegram", "detail": str(exc)}
                    status = f"error:{exc}"
                self.db.add_notification(
                    company_id=profile.company_id,
                    item_id=item_id,
                    channel="telegram",
                    title=title,
                    message=message,
                    status=status,
                )
                outcomes.append(res)

        if cfg["email_enabled"] and cfg["smtp_host"] and cfg["email_to"]:
            smtp_pass = self.secrets.get_secret(profile.company_id, "notify_smtp_password") or ""
            try:
                res = send_smtp_email(
                    smtp_host=cfg["smtp_host"],
                    smtp_port=cfg["smtp_port"],
                    username=cfg["smtp_user"],
                    password=smtp_pass,
                    to_email=cfg["email_to"],
                    subject=f"[{profile.display_name}] {title}",
                    body=f"{title}\n\n{message}\n\nKaynak: {url}",
                )
                status = "sent"
            except Exception as exc:
                res = {"ok": False, "channel": "email", "detail": str(exc)}
                status = f"error:{exc}"
            self.db.add_notification(
                company_id=profile.company_id,
                item_id=item_id,
                channel="email",
                title=title,
                message=message,
                status=status,
            )
            outcomes.append(res)

        return outcomes

    def notify_item(
        self,
        *,
        profile: CompanyProfile,
        title: str,
        message: str,
        url: str = "",
        item_id: int | None = None,
        respect_quiet_hours: bool = True,
    ) -> list[dict[str, Any]]:
        cfg = self.get_channel_config(profile.company_id)
        quiet = respect_quiet_hours and is_within_quiet_hours(profile.quiet_hours_start, profile.quiet_hours_end)
        outcomes: list[dict[str, Any]] = []

        if quiet:
            # Queue notification during quiet hours without firing live SSE popup or external channels
            self.db.add_notification(
                company_id=profile.company_id,
                item_id=item_id,
                channel="in_app" if cfg["in_app"] else "queue",
                title=title,
                message=message,
                status="queued_quiet_hours",
            )
            outcomes.append({"channel": "in_app" if cfg["in_app"] else "queue", "ok": True, "quiet": True})
            return outcomes

        if cfg["in_app"]:
            rec = self.db.add_notification(
                company_id=profile.company_id,
                item_id=item_id,
                channel="in_app",
                title=title,
                message=message,
                status="sent",
            )
            self.event_hub.publish(
                {
                    "type": "new_alert",
                    "company_id": profile.company_id,
                    "notification": rec,
                    "url": url,
                }
            )
            outcomes.append({"channel": "in_app", "ok": True, "quiet": False})

        outcomes.extend(
            self._dispatch_external_channels(
                profile=profile,
                cfg=cfg,
                title=title,
                message=message,
                url=url,
                item_id=item_id,
            )
        )
        return outcomes

    def flush_queued_notifications(self, profile: CompanyProfile) -> list[dict[str, Any]]:
        """Flush notifications queued during quiet hours once quiet hours have ended."""
        if is_within_quiet_hours(profile.quiet_hours_start, profile.quiet_hours_end):
            return []
        queued = self.db.list_queued_notifications(profile.company_id)
        if not queued:
            return []

        cfg = self.get_channel_config(profile.company_id)
        flushed_outcomes: list[dict[str, Any]] = []
        for rec in queued:
            url = ""
            item_id = rec.get("item_id")
            if item_id:
                item = self.db.get_discovered_item(profile.company_id, int(item_id))
                if item:
                    url = item.get("url") or ""
                    if item.get("status") == "new":
                        self.db.update_item_status(profile.company_id, int(item_id), "notified")

            self.db.update_notification_status(int(rec["id"]), "sent")
            if cfg["in_app"]:
                updated_rec = dict(rec)
                updated_rec["status"] = "sent"
                self.event_hub.publish(
                    {
                        "type": "new_alert",
                        "company_id": profile.company_id,
                        "notification": updated_rec,
                        "url": url,
                    }
                )
            ext = self._dispatch_external_channels(
                profile=profile,
                cfg=cfg,
                title=rec["title"],
                message=rec["message"],
                url=url,
                item_id=item_id,
            )
            flushed_outcomes.append({"notification_id": rec["id"], "external": ext})
        return flushed_outcomes
