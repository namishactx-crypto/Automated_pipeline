"""
Stage 7 — Email Client.
Sends the QA bug report with screenshot attachments via SMTP.
"""
import os
import smtplib
from email import encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from loguru import logger

import config


def send_qa_report(story_key: str, bug_report: str, screenshots: list, overall: str):
    """
    Send an email with the QA bug report body and screenshots as attachments.
    Falls back to logging if SMTP is not configured.
    """
    if not config.SMTP_USER or not config.SMTP_PASSWORD:
        logger.warning(
            "[EMAIL] SMTP credentials not configured — printing report to console instead.\n"
            "  Set SMTP_USER and SMTP_PASSWORD in .env to enable real email delivery."
        )
        logger.info(f"\n{'='*60}\nQA REPORT FOR {story_key}\n{'='*60}\n{bug_report}\n{'='*60}")
        return

    subject = f"QA Report — {story_key} — {overall}"
    from_addr = config.EMAIL_FROM or config.SMTP_USER
    to_addr   = config.EMAIL_TO

    msg = MIMEMultipart()
    msg["Subject"] = subject
    msg["From"]    = from_addr
    msg["To"]      = to_addr

    # Body: plain text + Markdown version
    msg.attach(MIMEText(bug_report, "plain"))

    # Attach screenshots
    for path in screenshots:
        if not os.path.exists(path):
            continue
        with open(path, "rb") as fh:
            part = MIMEBase("image", "png")
            part.set_payload(fh.read())
        encoders.encode_base64(part)
        part.add_header(
            "Content-Disposition",
            "attachment",
            filename=os.path.basename(path),
        )
        msg.attach(part)
        logger.debug(f"[EMAIL] Attaching {os.path.basename(path)}")

    last_exc = None
    for attempt in range(1, 3):
        try:
            with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=60) as smtp:
                smtp.ehlo()
                smtp.starttls()
                smtp.ehlo()
                smtp.login(config.SMTP_USER, config.SMTP_PASSWORD)
                smtp.sendmail(from_addr, [to_addr], msg.as_string())
            logger.success(f"[EMAIL] ✅ QA report sent to {to_addr} (subject: {subject})")
            return
        except Exception as exc:
            last_exc = exc
            logger.warning(f"[EMAIL] Attempt {attempt} failed: {exc} — {'retrying' if attempt < 2 else 'giving up'}")
    logger.error(f"[EMAIL] Failed to send email after 2 attempts: {last_exc}")
    # Non-fatal — pipeline continues
