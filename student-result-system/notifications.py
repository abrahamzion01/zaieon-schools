"""Optional email notifications for admissions and feedback.

Email is disabled unless SMTP is configured. When it is unconfigured (or the
recipient address is missing or malformed), sending is skipped and the caller
continues normally, so the web flows never depend on an email provider.

Configuration (environment variables):

    ZAIEON_SMTP_HOST        SMTP server hostname (enables email when set)
    ZAIEON_SMTP_PORT        Port, default 587
    ZAIEON_SMTP_USERNAME    Optional login username
    ZAIEON_SMTP_PASSWORD    Optional login password
    ZAIEON_SMTP_FROM        From address, default username or no-reply@localhost
    ZAIEON_SMTP_USE_TLS     StartTLS, default on (set 0 to disable)
"""

import logging
import os
import smtplib
from email.message import EmailMessage
from email.utils import parseaddr

logger = logging.getLogger("zaieon.notifications")


def email_is_configured():
    return bool(os.environ.get("ZAIEON_SMTP_HOST"))


def _valid_recipient(address):
    if not address:
        return None
    recipient = parseaddr(address)[1].strip()
    if not recipient or "@" not in recipient:
        return None
    return recipient


def send_email(to_address, subject, body):
    """Send one plain-text email. Returns 'sent', 'skipped', or 'failed'."""
    recipient = _valid_recipient((to_address or "").strip())
    if recipient is None:
        return "skipped"

    if not email_is_configured():
        logger.info(
            "Email skipped (SMTP not configured): %s -> %s",
            subject, recipient,
        )
        return "skipped"

    message = EmailMessage()
    message["From"] = (
        os.environ.get("ZAIEON_SMTP_FROM")
        or os.environ.get("ZAIEON_SMTP_USERNAME")
        or "no-reply@localhost"
    )
    message["To"] = recipient
    message["Subject"] = subject
    message.set_content(body)

    host = os.environ["ZAIEON_SMTP_HOST"]
    try:
        port = int(os.environ.get("ZAIEON_SMTP_PORT", "587"))
    except ValueError:
        port = 587
    use_tls = os.environ.get(
        "ZAIEON_SMTP_USE_TLS", "1"
    ).lower() not in {"0", "false", "no", "off"}

    try:
        with smtplib.SMTP(host, port, timeout=10) as smtp:
            if use_tls:
                smtp.starttls()
            username = os.environ.get("ZAIEON_SMTP_USERNAME")
            password = os.environ.get("ZAIEON_SMTP_PASSWORD")
            if username and password:
                smtp.login(username, password)
            smtp.send_message(message)
    except (OSError, smtplib.SMTPException) as error:
        logger.warning("Email to %s failed: %s", recipient, error)
        return "failed"
    return "sent"


def send_admission_received(to_address, school_name, applicant_name):
    """Acknowledge a submitted admission application."""
    return send_email(
        to_address,
        f"Application received — {school_name}",
        (
            f"Dear {applicant_name or 'Applicant'},\n\n"
            f"Thank you for applying to {school_name}. Your application has "
            "been received and the school office will review it.\n\n"
            "If it is approved, we will email your child's login details to "
            "this address.\n\n"
            f"{school_name}"
        ),
    )


def send_admission_approved(to_address, school_name, applicant_name,
                            username, temporary_password,
                            registration_number, login_url):
    """Send approved applicant their new student credentials."""
    return send_email(
        to_address,
        f"Admission approved — {school_name}",
        (
            f"Dear {applicant_name or 'Applicant'},\n\n"
            f"We are pleased to confirm that the application to "
            f"{school_name} has been approved.\n\n"
            f"Username: {username}\n"
            f"Temporary password: {temporary_password}\n"
            f"Registration number: {registration_number}\n\n"
            f"Sign in at {login_url} and change the temporary password when "
            "prompted. Please keep these details private.\n\n"
            f"{school_name}"
        ),
    )


def send_admission_declined(to_address, school_name, applicant_name):
    """Notify an applicant that their application was not successful."""
    return send_email(
        to_address,
        f"Admission decision — {school_name}",
        (
            f"Dear {applicant_name or 'Applicant'},\n\n"
            f"Thank you for your interest in {school_name}. After reviewing "
            "the application, the school is unable to offer a place at this "
            "time.\n\n"
            "You are welcome to contact the school office for guidance on "
            "future applications.\n\n"
            f"{school_name}"
        ),
    )


def send_feedback_received(to_address, name):
    """Acknowledge community feedback when the sender left an email."""
    return send_email(
        to_address,
        "Thank you for your feedback",
        (
            f"Dear {name or 'Friend'},\n\n"
            "Thank you for contacting ZAIEON Schools. Your feedback has been "
            "received and the school administration will review it.\n\n"
            "ZAIEON Schools"
        ),
    )
