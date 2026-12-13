"""Notification email sending via SMTP.

Modes (see config.Settings.SMTP_HOST):
- ``SMTP_HOST`` unset: misconfiguration. validate() refuses to start, and
  sending here fails (returns False) rather than pretending success.
- ``SMTP_HOST`` empty: explicit mock/no-mail mode for tests and local dev.
  The signed download URL is a bearer credential, so it is never logged.
- Any hostname, including "localhost": a real relay attempt.
"""
import smtplib
import ssl
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from html import escape

from .config import settings


def send_download_email(to_email: str, subject: str, url: str, zip_size: int, count: int) -> bool:
    if settings.SMTP_HOST is None:
        print("[EMAIL ERROR] SMTP_HOST is not set; notification not sent")
        return False
    if settings.SMTP_HOST == "":
        # Mock mode: note the recipient only — never the signed URL.
        print(f"[EMAIL-MOCK] notification for {to_email} suppressed (SMTP_HOST empty)")
        return True
    if bool(settings.SMTP_USER) != bool(settings.SMTP_PASSWORD):
        print("[EMAIL ERROR] SMTP_USER and SMTP_PASSWORD must be set together")
        return False
    if settings.SMTP_USER and not settings.SMTP_TLS:
        # Never send credentials over a plaintext connection. Unauthenticated
        # relays (e.g. a local Postfix) remain usable without TLS.
        print("[EMAIL ERROR] refusing to send SMTP credentials without TLS (set SMTP_TLS=true)")
        return False
    if not settings.SMTP_FROM:
        print("[EMAIL ERROR] SMTP_FROM is not set; notification not sent")
        return False

    clean_subject = " ".join((subject or "").split())
    safe_subject = escape(clean_subject)
    safe_url = escape(url, quote=True)
    size_mb = zip_size / (1024 * 1024)
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"Bijlagen beschikbaar: {clean_subject}"
    msg["From"] = f"{settings.SMTP_FROM_NAME} <{settings.SMTP_FROM}>"
    msg["To"] = to_email

    text = (
        f'De bijlagen van uw e-mail "{clean_subject}" zijn verplaatst naar het archief.\n\n'
        f"Aantal bijlagen: {count}\nTotale grootte: {size_mb:.2f} MB\n\n"
        f"Download:\n{url}\n"
    )
    html = (
        f"<p>De bijlagen van uw e-mail <strong>{safe_subject}</strong> zijn verplaatst naar het archief.</p>"
        f"<ul><li>Aantal bijlagen: {count}</li><li>Totale grootte: {size_mb:.2f} MB</li></ul>"
        f"<p><a href=\"{safe_url}\">Download de bijlagen</a>.</p>"
    )
    msg.attach(MIMEText(text, "plain"))
    msg.attach(MIMEText(html, "html"))

    try:
        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=15) as s:
            if settings.SMTP_TLS:
                # Verify the relay's certificate and hostname.
                s.starttls(context=ssl.create_default_context())
            if settings.SMTP_USER and settings.SMTP_PASSWORD:
                s.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            s.send_message(msg)
        return True
    except Exception as exc:  # pragma: no cover - network
        print(f"[EMAIL ERROR] {exc}")
        return False
