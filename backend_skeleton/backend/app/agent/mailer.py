import os
import smtplib
from email.message import EmailMessage

from app.agent import owners  # noqa: F401  (importing it loads .env)


def send_email(to: str, subject: str, body: str) -> None:
    user = os.environ.get("SMTP_USER")
    password = os.environ.get("SMTP_APP_PASSWORD")
    if not user or not password:
        raise RuntimeError("SMTP_USER or SMTP_APP_PASSWORD is missing in .env")
    msg = EmailMessage()
    msg["From"] = user
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=15) as server:
        server.login(user, password)
        server.send_message(msg)