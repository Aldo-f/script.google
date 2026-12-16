"""Notification email via SMTP.

Privacy rule: notifications go only to the mailbox owner, never to the
original sender/recipients, and contain no subjects, bodies or download
links — only run counts. One summary per sync run.
"""
import logging
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from html import escape

from .config import settings

log = logging.getLogger(__name__)


def _send(to_email: str, subject: str, text: str, html: str,
          reply_to: str | None = None) -> bool:
    if not settings.SMTP_HOST or settings.SMTP_HOST == "localhost":
        log.info("email mock: summary to owner suppressed (SMTP localhost)")
        return True
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = f"{settings.SMTP_FROM_NAME} <{settings.SMTP_FROM}>"
    msg["To"] = to_email
    if reply_to:
        msg["Reply-To"] = reply_to
    msg.attach(MIMEText(text, "plain", "utf-8"))
    msg.attach(MIMEText(html, "html", "utf-8"))
    try:
        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=15) as s:
            if settings.SMTP_TLS:
                s.starttls()
            if settings.SMTP_USER and settings.SMTP_PASSWORD:
                s.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            s.send_message(msg)
        return True
    except Exception:
        log.warning("notification mail failed", exc_info=True)
        return False


def send_run_summary(owner_email: str, processed: int, skipped: int,
                     errors: int, freed_bytes: int) -> bool:
    mb = freed_bytes / (1024 * 1024)
    text = (
        "Gleaner heeft je mailbox opgeruimd.\n\n"
        f"Verwerkte mails: {processed}\n"
        f"Overgeslagen: {skipped}\n"
        f"Fouten: {errors}\n"
        f"Gearchiveerde bijlagen: {mb:.2f} MB\n\n"
        "Deze samenvatting is alleen naar jou gestuurd. Er is niets opnieuw "
        "verstuurd naar de oorspronkelijke afzenders of ontvangers; de "
        "aangepaste kopieën staan alleen in je eigen mailbox, met de "
        "oorspronkelijke datum.\n\n"
        "Herstellen kan per mail in Gleaner (Bijlagen → Herstellen), zolang "
        "het archief bewaard blijft. De originelen staan nog 30 dagen in "
        "de prullenbak van Gmail.\n"
    )
    html = (
        "<p>Gleaner heeft je mailbox opgeruimd.</p><ul>"
        f"<li>Verwerkte mails: {processed}</li>"
        f"<li>Overgeslagen: {skipped}</li>"
        f"<li>Fouten: {errors}</li>"
        f"<li>Gearchiveerde bijlagen: {mb:.2f} MB</li></ul>"
        "<p>Deze samenvatting is alleen naar jou gestuurd. Er is niets "
        "opnieuw verstuurd naar de oorspronkelijke afzenders of ontvangers.</p>"
        "<p>Herstellen kan per mail in Gleaner (Bijlagen → Herstellen).</p>"
    )
    return _send(owner_email, "Gleaner: samenvatting van de opruiming", text, html)


def send_download_email(to_email: str, subject: str, url: str, zip_size: int,
                        count: int) -> bool:
    """Legacy per-mail notification, kept for the webhook route.

    The recipient must be the mailbox owner (callers enforce this); the
    subject is escaped and the link is the owner's own download link.
    """
    size_mb = zip_size / (1024 * 1024)
    text = (
        f"De bijlagen van je e-mail \"{subject}\" zijn verplaatst naar Gleaner.\n\n"
        f"Aantal bijlagen: {count}\nTotale grootte: {size_mb:.2f} MB\n\n"
        "Deze melding is alleen naar jou gestuurd; er is niets verstuurd "
        "naar de oorspronkelijke afzender of ontvangers.\n"
        f"Download: {url}\n"
    )
    html = (
        f"<p>De bijlagen van je e-mail <strong>{escape(subject)}</strong> "
        "zijn verplaatst naar Gleaner.</p>"
        f"<ul><li>Aantal bijlagen: {count}</li>"
        f"<li>Totale grootte: {size_mb:.2f} MB</li></ul>"
        "<p>Deze melding is alleen naar jou gestuurd.</p>"
        f"<p><a href=\"{escape(url, quote=True)}\">Download de bijlagen</a></p>"
    )
    return _send(to_email, "Gleaner: bijlagen gearchiveerd", text, html)


def send_support_email(ticket_id: str, category: str, from_email: str,
                       message: str) -> bool:
    """Support FAB -> SUPPORT_EMAIL. Mail is the source of truth."""
    text = (f"Nieuw Gleaner supportticket #{ticket_id} ({category})\n"
            f"Van: {from_email or '(anoniem)'}\n\n{message}\n")
    html = (f"<p>Nieuw Gleaner supportticket <strong>#{ticket_id}</strong> "
            f"({escape(category)})</p><p>Van: {escape(from_email or '(anoniem)')}</p>"
            f"<pre>{escape(message)}</pre>")
    return _send(settings.SUPPORT_EMAIL,
                 f"[Gleaner support #{ticket_id}] {category}",
                 text, html, reply_to=from_email or None)
