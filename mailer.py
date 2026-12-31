import base64
import imaplib
import mimetypes
import os
import smtplib
import time
from email.message import EmailMessage
from pathlib import Path
from typing import Sequence
import requests


def _post_via_apps_script(
    mode: str,
    recipient: str,
    subject: str,
    body: str,
    attachments: Sequence[Path],
    in_reply_to: str = "",
) -> None:
    webhook_url = os.getenv("GMAIL_WEBHOOK_URL", "").strip()
    webhook_secret = os.getenv("GMAIL_WEBHOOK_SECRET", "").strip()
    if not webhook_url:
        raise RuntimeError("GMAIL_WEBHOOK_URL is not configured.")

    encoded_attachments = []
    for file_path in attachments:
        ctype, _ = mimetypes.guess_type(str(file_path))
        encoded_attachments.append({
            "filename": file_path.name,
            "mime_type": ctype or "application/octet-stream",
            "content_base64": base64.b64encode(file_path.read_bytes()).decode("ascii"),
        })

    resp = requests.post(
        webhook_url,
        json={
            "secret": webhook_secret,
            "mode": mode,
            "to": recipient,
            "subject": subject,
            "body": body,
            "in_reply_to": in_reply_to,
            "attachments": encoded_attachments,
        },
        timeout=35,
    )
    resp.raise_for_status()
    data = resp.json()
    if not data.get("ok"):
        raise RuntimeError(f"Gmail bridge error: {data.get('error', data)}")


def _build_message(
    sender: str,
    recipient: str,
    subject: str,
    body: str,
    attachments: Sequence[Path],
    in_reply_to: str = "",
) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = recipient
    msg["Subject"] = subject
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = in_reply_to
    msg.set_content(body)

    for file_path in attachments:
        ctype, _ = mimetypes.guess_type(str(file_path))
        if ctype:
            maintype, subtype = ctype.split("/", 1)
        else:
            maintype, subtype = "application", "octet-stream"
        msg.add_attachment(
            file_path.read_bytes(),
            maintype=maintype,
            subtype=subtype,
            filename=file_path.name,
        )
    return msg


def send_email(
    gmail_address: str,
    app_password: str,
    recipient: str,
    subject: str,
    body: str,
    attachments: Sequence[Path],
    in_reply_to: str = "",
) -> None:
    """Send email via HTTPS Apps Script bridge (for Render) or Gmail SMTP SSL locally."""
    if os.getenv("GMAIL_WEBHOOK_URL", "").strip():
        _post_via_apps_script("send", recipient, subject, body, attachments, in_reply_to=in_reply_to)
        return

    msg = _build_message(gmail_address, recipient, subject, body, attachments, in_reply_to=in_reply_to)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as smtp:
        smtp.login(gmail_address, app_password)
        smtp.send_message(msg)


def save_gmail_draft(
    gmail_address: str,
    app_password: str,
    recipient: str,
    subject: str,
    body: str,
    attachments: Sequence[Path],
) -> None:
    """Save Gmail draft via HTTPS Apps Script bridge (for Render) or Gmail IMAP locally."""
    if os.getenv("GMAIL_WEBHOOK_URL", "").strip():
        _post_via_apps_script("draft", recipient, subject, body, attachments)
        return

    msg = _build_message(gmail_address, recipient, subject, body, attachments)
    with imaplib.IMAP4_SSL("imap.gmail.com", 993) as imap:
        imap.login(gmail_address, app_password)
        imap.append(
            '"[Gmail]/Drafts"',
            "\\Draft",
            imaplib.Time2Internaldate(time.time()),
            msg.as_bytes(),
        )
