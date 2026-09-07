"""Recovery links go only to the account email over authenticated TLS SMTP."""
import os
import smtplib
import ssl
from email.message import EmailMessage
from urllib.parse import urlencode, urlsplit


def deliver(email, token, purpose):
    origin = os.environ.get("AUTH_PUBLIC_ORIGIN", "").rstrip("/")
    host = os.environ.get("SMTP_HOST", "")
    sender = os.environ.get("SMTP_FROM", "")
    if not host or not sender or urlsplit(origin).scheme != "https":
        raise RuntimeError("Recovery mail is not configured")
    message = EmailMessage()
    message["From"], message["To"] = sender, email
    message["Subject"] = "Verify your email" if purpose == "verify" else "Reset your password"
    message.set_content("Open this link to continue:\n" + origin + "/#recovery?" +
        urlencode({"purpose": purpose, "token": token}) + "\nIf you did not request this, ignore this email.")
    with smtplib.SMTP_SSL(host, int(os.environ.get("SMTP_PORT", "465")),
                          timeout=15, context=ssl.create_default_context()) as smtp:
        # Google displays app passwords in four groups. Accept a value pasted
        # with those spaces so the production path matches Google's UI.
        smtp.login(os.environ["SMTP_USERNAME"],
                   "".join(os.environ["SMTP_PASSWORD"].split()))
        smtp.send_message(message)
