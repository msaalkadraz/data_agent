"""Multi-channel notification senders and live SSE event hub."""

from __future__ import annotations

import asyncio
import platform
import smtplib
import subprocess
import threading
from email.message import EmailMessage
from typing import Any

import httpx

from macro_agent.security.sandbox import validate_public_url


class EventHub:
    """Thread-safe pub/sub bridge for real-time GUI Server-Sent Events (SSE)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: list[tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]] = []

    def subscribe(self, loop: asyncio.AbstractEventLoop) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=100)
        with self._lock:
            self._subscribers.append((loop, queue))
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        with self._lock:
            self._subscribers = [(lp, q) for lp, q in self._subscribers if q is not queue]

    def publish(self, event: dict[str, Any]) -> None:
        with self._lock:
            subs = list(self._subscribers)
        for loop, queue in subs:
            try:
                loop.call_soon_threadsafe(self._safe_put, queue, event)
            except Exception:
                pass

    @staticmethod
    def _safe_put(queue: asyncio.Queue[dict[str, Any]], event: dict[str, Any]) -> None:
        if queue.full():
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        queue.put_nowait(event)


def send_os_desktop_notification(title: str, message: str) -> dict[str, Any]:
    system = platform.system().lower()
    try:
        if system == "linux":
            proc = subprocess.run(
                ["notify-send", title[:80], message[:240]],
                check=False,
                capture_output=True,
                text=True,
                timeout=3,
            )
            ok = proc.returncode == 0
            detail = "notify-send" if ok else (proc.stderr.strip() or f"notify-send exit {proc.returncode}")
            return {"ok": ok, "channel": "desktop", "detail": detail}
        if system == "darwin":
            safe_msg = message[:200].replace('"', " ")
            safe_title = title[:60].replace('"', " ")
            script = f'display notification "{safe_msg}" with title "{safe_title}"'
            proc = subprocess.run(
                ["osascript", "-e", script],
                check=False,
                capture_output=True,
                text=True,
                timeout=3,
            )
            ok = proc.returncode == 0
            detail = "osascript" if ok else (proc.stderr.strip() or f"osascript exit {proc.returncode}")
            return {"ok": ok, "channel": "desktop", "detail": detail}
        if system == "windows":
            safe_title = title[:80].replace("'", " ").replace('"', " ")
            safe_msg = message[:240].replace("'", " ").replace('"', " ")
            ps_script = (
                "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
                "$xml = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent("
                "[Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
                "$texts = $xml.GetElementsByTagName('text');"
                f"$texts.Item(0).AppendChild($xml.CreateTextNode('{safe_title}')) > $null;"
                f"$texts.Item(1).AppendChild($xml.CreateTextNode('{safe_msg}')) > $null;"
                "$toast = [Windows.UI.Notifications.ToastNotification]::new($xml);"
                "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('MacroReportAgent').Show($toast)"
            )
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
                check=False,
                capture_output=True,
                text=True,
                timeout=5,
            )
            ok = proc.returncode == 0
            detail = "windows-toast" if ok else (proc.stderr.strip() or f"powershell exit {proc.returncode}")
            return {"ok": ok, "channel": "desktop", "detail": detail}
        return {"ok": False, "channel": "desktop", "detail": f"Unsupported OS desktop notifier: {system}"}
    except Exception as exc:
        return {"ok": False, "channel": "desktop", "detail": str(exc)}


def send_webhook_notification(webhook_url: str, title: str, message: str, url: str = "") -> dict[str, Any]:
    safe_url = validate_public_url(webhook_url)
    body_text = f"**{title}**\n{message}" + (f"\n{url}" if url else "")
    # Compatible payload keys for Slack, Discord, and Teams incoming webhooks
    payload = {
        "text": body_text,
        "content": body_text,
        "title": title,
        "summary": message,
    }
    with httpx.Client(timeout=12.0, follow_redirects=False) as client:
        resp = client.post(safe_url, json=payload)
        resp.raise_for_status()
    return {"ok": True, "channel": "webhook", "status_code": resp.status_code}


def send_telegram_notification(bot_token: str, chat_id: str, title: str, message: str, url: str = "") -> dict[str, Any]:
    api_url = validate_public_url(f"https://api.telegram.org/bot{bot_token}/sendMessage")
    text = f"{title}\n\n{message}" + (f"\n\n{url}" if url else "")
    with httpx.Client(timeout=12.0, follow_redirects=False) as client:
        resp = client.post(api_url, json={"chat_id": chat_id, "text": text[:4000]})
        resp.raise_for_status()
    return {"ok": True, "channel": "telegram", "status_code": resp.status_code}


def send_smtp_email(
    *,
    smtp_host: str,
    smtp_port: int,
    username: str,
    password: str,
    to_email: str,
    subject: str,
    body: str,
    from_email: str = "",
) -> dict[str, Any]:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = from_email or username or "noreply@macro-agent.local"
    msg["To"] = to_email
    msg.set_content(body)

    port = int(smtp_port)
    if port == 465:
        with smtplib.SMTP_SSL(smtp_host, port, timeout=15) as server:
            if username and password:
                server.login(username, password)
            server.send_message(msg)
    else:
        with smtplib.SMTP(smtp_host, port, timeout=15) as server:
            server.ehlo()
            if server.has_extn("starttls"):
                server.starttls()
                server.ehlo()
            if username and password:
                server.login(username, password)
            server.send_message(msg)
    return {"ok": True, "channel": "email", "to": to_email}
