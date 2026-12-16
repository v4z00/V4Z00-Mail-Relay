"""Run only in egress. TLS and login; deliberately never MAIL/RCPT/DATA."""

import os
import smtplib
import ssl
from app.bindings import read_bindings
from app.revisions import Revisions
from app.smtp import read_secret, Tokens


def main():
    try:
        if os.environ.get("MANAGEMENT_MODE", "standalone") == "ansible":
            bindings = Revisions().get().bindings
        else:
            bindings = read_bindings()
        profile = bindings.accounts[0].profile
        context = ssl.create_default_context()
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        cls = smtplib.SMTP_SSL if profile.security == "tls" else smtplib.SMTP
        kwargs = {"context": context} if profile.security == "tls" else {}
        with cls(profile.server, profile.port, timeout=30, **kwargs) as smtp:
            smtp.ehlo()
            if profile.security == "starttls":
                smtp.starttls(context=context)
                smtp.ehlo()
            if profile.kind in ("m365", "google"):
                token = Tokens().get(profile)
                smtp.auth(
                    "XOAUTH2",
                    lambda challenge=None: (
                        f"user={profile.username}\x01auth=Bearer {token}\x01\x01"
                        if challenge is None
                        else ""
                    ),
                )
            elif profile.username:
                smtp.login(profile.username, read_secret(profile))
        print("PASS: verified upstream TLS and authentication; no message sent")
    except Exception as exc:
        print("FAIL: upstream preflight (" + type(exc).__name__ + ")")
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
