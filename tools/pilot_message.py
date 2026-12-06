"""Single authorized pilot message, run inside ingress with JSON on stdin.
An exclusive durable marker is created BEFORE sending. Never auto-retry ambiguity.
The caller mounts a dedicated private /status directory for this tool only.
"""

import json
import os
import smtplib
import ssl
import sys
from email.message import EmailMessage
from pathlib import Path
from app.config import parse


def main():
    request = json.load(sys.stdin)
    if set(request) != {"recipient", "message_id"}:
        raise SystemExit("Invalid request")
    config = parse(Path("/runtime/active.yml").read_text())
    host = config.find_host("127.0.0.1")
    message = EmailMessage()
    message["From"] = host.sender
    message["To"] = request["recipient"]
    message["Subject"] = "V4Z00 Mail Relay: Docker pilot / Docker-Pilottest"
    message["Message-ID"] = request["message_id"]
    message.set_content(
        "Authorized single relay test. Freigegebener einzelner Relay-Test.\n"
    )
    marker = Path("/status/mail-attempted")
    with marker.open("x") as stream:
        stream.write(request["message_id"] + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    directory = os.open(marker.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    context = ssl.create_default_context(cafile="/run/secrets/smtp.crt")
    try:
        with smtplib.SMTP("localhost", 587, timeout=30) as smtp:
            smtp.ehlo()
            smtp.starttls(context=context)
            smtp.ehlo()
            smtp.send_message(message)
        print("PASS: single test message accepted by durable queue")
    except Exception as exc:
        print("UNKNOWN/FAIL: do not resend automatically (" + type(exc).__name__ + ")")
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
