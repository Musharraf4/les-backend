# company_pipeline/integrations/sendgrid.py
from __future__ import annotations
import requests
from django.conf import settings
from typing import Optional, Dict, Any, List

SENDGRID_API_BASE = "https://api.sendgrid.com/v3"


def _headers() -> Dict[str, str]:
    return {
        "Authorization": f"Bearer {settings.SENDGRID_API_KEY}",
        "Content-Type": "application/json",
    }


def create_batch_id() -> str:
    r = requests.post(f"{SENDGRID_API_BASE}/mail/batch", headers=_headers(), timeout=15)
    r.raise_for_status()
    return r.json()["batch_id"]


def schedule_single(
    *,
    to_email: str,
    from_email: str,
    subject: str,
    html: str,
    text: str,
    batch_id: Optional[str] = None,
    send_at_unix: Optional[int] = None,  # ← now optional; None = send immediately
    custom_args: Optional[Dict[str, Any]] = None,
    attachments: Optional[List[Dict[str, Any]]] = None,  # <<< NEW

) -> Optional[str]:
    """
    If send_at_unix is None => SendGrid sends immediately.
    If send_at_unix is an int (unix epoch seconds) => SendGrid schedules for that time.
    Returns sg_message_id (may be None if SendGrid doesn't return it).
    """
    # Personalization block (subject here is fine; top-level also works)
    personalization = {
        "to": [{"email": to_email}],
        "subject": subject,
        "custom_args": custom_args or {},
    }
    # Only include send_at when we actually want SendGrid to schedule it
    if send_at_unix is not None:
        personalization["send_at"] = int(send_at_unix)

    payload: Dict[str, Any] = {
        "personalizations": [personalization],
        "from": {"email": from_email,
                 "name": "Mckinley SPAC"
                 },
        "content": [
            {"type": "text/plain", "value": text or " "},
            {"type": "text/html", "value": html or "<html></html>"},
        ],
        "mail_settings": {"sandbox_mode": {"enable": False}},
    }

    if batch_id:
        payload["batch_id"] = batch_id

    if attachments:
        payload["attachments"] = attachments

    r = requests.post(
        f"{SENDGRID_API_BASE}/mail/send",
        headers=_headers(),
        json=payload,
        timeout=20,
    )

    if r.status_code not in (200, 202):
        # Bubble up useful error info
        try:
            err = r.json()
        except Exception:
            err = r.text
        raise RuntimeError(f"SendGrid error: {r.status_code} {err}")

    # Header names are case-insensitive, but we check both common variants
    return r.headers.get("X-Message-Id") or r.headers.get("X-Message-ID")

