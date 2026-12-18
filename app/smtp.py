"""TLS ingress -> durable Postfix queue -> authenticated TLS egress.

Only the ingress is exposed. Queue handoff and egress listen on loopback in
the relay container. Postfix delivers one recipient per egress transaction.
"""

import asyncio
import hashlib
import json
import logging
import os
import re
import signal
import smtplib
import ssl
import threading
import time
from email import policy
from email.parser import BytesParser
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from aiosmtpd.controller import Controller

from .bindings import DeliveryPolicyError, DeliveryPolicyReason
from .config import parse, revision
from .revisions import HOLD, Revisions
from .store import atomic_write

log = logging.getLogger("mailrelay")
ROUTE_HEADER = "X-V4Z00-Route"
# Client limit: DATA bytes on the wire, advertised as SIZE by the ingress.
MAX_MESSAGE = 10 * 1024 * 1024
# Handoff limit: serialized bytes after the header rewrite. The distance to
# Postfix message_size_limit (11 MiB, docker/main.cf) covers its Received header,
# envelope and queue record overhead.
MAX_HANDOFF = MAX_MESSAGE + 256 * 1024
# Loopback limit: Postfix has already accepted the message. Dot stuffing can add
# one byte to every three-byte line; a rejection here would bounce accepted mail.
MAX_EGRESS = 16 * 1024 * 1024
# Postfix smtpd_recipient_limit; further recipients need another transaction.
MAX_RECIPIENTS = 1000


class MessageTooLarge(Exception):
    """Permanent size rejection; retrying the same bytes cannot succeed."""


class InvalidCredentialFile(ValueError):
    """A provider credential file failed the local safety checks."""


def wire_size(content):
    """Message size as smtplib sends it, without transparent dot stuffing."""
    return len(content) + (0 if content.endswith(b"\r\n") else 2)


class Configuration:
    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.Lock()
        self.text = None
        self.config = None
        self.revision = None

    def get(self):
        text = self.path.read_text()
        with self.lock:
            if text != self.text:
                config = parse(text)
                self.config, self.text, self.revision = config, text, revision(text)
            return self.config


def prepare_message(content, host, config, peer):
    message = BytesParser(policy=policy.SMTP).parsebytes(content)
    if message.defects:
        raise ValueError("Malformed message")
    for name in list(message.keys()):
        if name.lower().startswith("x-v4z00-") or name.lower() in (
            "bcc",
            "resent-bcc",
            "return-path",
        ):
            del message[name]
    if host.sender:
        for name in ("From", "Sender", "Resent-From", "Resent-Sender"):
            if name in message:
                del message[name]
        message["From"] = host.sender
    message[ROUTE_HEADER] = host.profile
    message["Received"] = (
        f"from {host.id} ([{peer}]) by {config.hostname} with ESMTPS; {formatdate(localtime=False)}"
    )
    return message.as_bytes()


def enqueue(sender, recipients, content):
    with smtplib.SMTP(
        "127.0.0.1", int(os.environ.get("QUEUE_PORT", "2525")), timeout=30
    ) as smtp:
        # smtplib.sendmail would queue the accepted part of a mixed recipient list.
        # The client would then retry everybody. Send DATA for all or for nobody.
        smtp.ehlo_or_helo_if_needed()
        options = [f"size={len(content)}"] if smtp.has_extn("size") else []
        code, reply = smtp.mail(sender, options)
        if code != 250:
            raise smtplib.SMTPSenderRefused(code, reply, sender)
        for recipient in recipients:
            code, reply = smtp.rcpt(recipient)
            if code not in (250, 251):
                smtp.rset()
                raise smtplib.SMTPRecipientsRefused({recipient: (code, reply)})
        code, reply = smtp.data(content)
        if code != 250:
            raise smtplib.SMTPDataError(code, reply)


class Ingress:
    def __init__(self, configuration, queue=enqueue, hold=HOLD):
        self.configuration, self.queue, self.hold = configuration, queue, hold
        self.limit = asyncio.Semaphore(16)
        self.accepting = True
        self.active = 0

    async def handle_MAIL(self, server, session, envelope, address, options):
        if self.hold.exists():
            return "451 4.3.0 Activation in progress; please retry"
        try:
            if not self.configuration.get().find_host(session.peer[0]):
                return "550 5.7.1 Host not allowed"
        except Exception:
            return "451 4.3.0 Configuration unavailable"
        envelope.mail_from, envelope.mail_options = address, options
        return "250 2.1.0 Sender accepted"

    async def handle_RCPT(self, server, session, envelope, address, options):
        if len(envelope.rcpt_tos) >= MAX_RECIPIENTS:
            return "452 4.5.3 Too many recipients"
        envelope.rcpt_tos.append(address)
        return "250 2.1.5 Recipient accepted"

    async def handle_DATA(self, server, session, envelope):
        if not self.accepting:
            return "451 4.3.0 Shutting down; please retry"
        if self.hold.exists():
            return "451 4.3.0 Activation in progress; please retry"
        self.active += 1
        try:
            config = self.configuration.get()
            host = config.find_host(session.peer[0])
            if not host:
                return "550 5.7.1 Host not allowed"
            content = prepare_message(
                envelope.original_content, host, config, session.peer[0]
            )
            if wire_size(content) > MAX_HANDOFF:
                raise MessageTooLarge
            sender = (
                ""
                if envelope.mail_from in ("", "<>")
                else host.sender or envelope.mail_from
            )
            async with self.limit:
                await asyncio.to_thread(self.queue, sender, envelope.rcpt_tos, content)
            return "250 2.0.0 Accepted by durable queue"
        except MessageTooLarge:
            return "552 5.3.4 Message too large"
        except ValueError:
            return "550 5.6.0 Invalid message or configuration"
        except smtplib.SMTPRecipientsRefused as exc:
            if all(code >= 500 for code, _ in exc.recipients.values()):
                return "550 5.1.3 Recipient refused; message not queued"
            return "451 4.3.0 Queue unavailable; please retry"
        except Exception as exc:
            if getattr(exc, "smtp_code", None) == 552:
                return "552 5.3.4 Message too large"
            log.warning("Queue handoff failed (%s)", type(exc).__name__)
            return "451 4.3.0 Queue unavailable; please retry"
        finally:
            self.active -= 1


def read_secret(profile):
    path = Path(profile.secret_file)
    # The schema permits only a direct file below /run/secrets, never an arbitrary path.
    if (
        path.is_symlink()
        or not path.is_file()
        or path.stat().st_size > 65536
        or path.stat().st_mode & 0o077
    ):
        raise InvalidCredentialFile("Invalid secret file")
    return path.read_text().rstrip("\r\n")


class Tokens:
    def __init__(self):
        self.cache = {}
        self.lock = threading.Lock()

    def get(self, profile):
        secret = read_secret(profile)
        key = (
            profile.id,
            profile.kind,
            profile.client_id,
            profile.tenant_id,
            profile.username,
            profile.certificate_thumbprint,
            hashlib.sha256(secret.encode()).hexdigest(),
        )
        with self.lock:
            self.cache = {
                k: v for k, v in self.cache.items() if k[0] != profile.id or k == key
            }
            if profile.kind == "m365":
                import msal

                if key not in self.cache:
                    self.cache[key] = msal.ConfidentialClientApplication(
                        profile.client_id,
                        authority=f"https://login.microsoftonline.com/{profile.tenant_id}",
                        client_credential={
                            "private_key": secret,
                            "thumbprint": profile.certificate_thumbprint,
                        }
                        if profile.certificate_thumbprint
                        else secret,
                        timeout=20,
                    )
                result = self.cache[key].acquire_token_for_client(
                    scopes=["https://outlook.office365.com/.default"]
                )
                if "access_token" not in result:
                    raise RuntimeError("OAuth token acquisition failed")
                return result["access_token"]
            from google.auth.transport.requests import Request
            from google.oauth2.credentials import Credentials

            if key not in self.cache:
                data = json.loads(secret)
                self.cache[key] = Credentials(
                    None,
                    refresh_token=data["refresh_token"],
                    token_uri="https://oauth2.googleapis.com/token",
                    client_id=data["client_id"],
                    client_secret=data["client_secret"],
                    scopes=["https://mail.google.com/"],
                )
            credentials = self.cache[key]
            if not credentials.valid:
                from functools import partial

                credentials.refresh(partial(Request(), timeout=20))
            if not credentials.token:
                raise RuntimeError("OAuth token acquisition failed")
            return credentials.token


def deliver(profile, hostname, sender, recipient, content, tokens):
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    connection = smtplib.SMTP_SSL if profile.security == "tls" else smtplib.SMTP
    kwargs = {"local_hostname": hostname, "timeout": 30}
    if profile.security == "tls":
        kwargs["context"] = context
    with connection(profile.server, profile.port, **kwargs) as smtp:
        smtp.ehlo()
        if profile.security == "starttls":
            smtp.starttls(context=context)
            smtp.ehlo()
        # Only the announcement made under TLS counts. Zero means no fixed limit.
        announced = str(smtp.esmtp_features.get("size", "")).strip()
        if re.fullmatch("[0-9]{1,20}", announced) and 0 < int(announced) < wire_size(
            content
        ):
            raise MessageTooLarge
        if profile.kind in ("m365", "google"):
            token = tokens.get(profile)
            # smtplib encodes the response. Never log SMTP debug or authentication payloads.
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
        refused = smtp.sendmail(sender, [recipient], content)
        if refused:
            raise smtplib.SMTPRecipientsRefused(refused)


class Egress:
    def __init__(self, configuration, transport=deliver, revisions=None, hold=HOLD):
        self.configuration, self.transport = configuration, transport
        self.revisions, self.hold = revisions, hold
        self.tokens = Tokens()
        self.bindings = None
        self.limit = asyncio.Semaphore(8)
        self.active = 0

    def snapshot(self):
        """Resolve configuration and policy once for a whole delivery."""
        if self.revisions:
            pair = self.revisions.get()
            return pair.config, pair.bindings
        return self.configuration.get(), self.bindings

    async def handle_NOOP(self, server, session, envelope, arg):
        if not self.revisions:
            return "250 OK"
        try:
            return "250 2.0.0 Revision " + self.revisions.get().id
        except Exception:
            return "451 4.3.0 Configuration unavailable"

    async def handle_RCPT(self, server, session, envelope, address, options):
        if envelope.rcpt_tos:
            return "452 4.5.3 One recipient per delivery transaction"
        envelope.rcpt_tos.append(address)
        return "250 2.1.5 Recipient accepted"

    async def handle_DATA(self, server, session, envelope):
        if self.hold.exists():
            return "451 4.3.0 Activation in progress; retained in queue"
        self.active += 1
        reason = "configuration_unavailable"
        used_default_route = False
        try:
            config, bindings = self.snapshot()
            reason = "queue_message_invalid"
            message = BytesParser(policy=policy.SMTP).parsebytes(
                envelope.original_content
            )
            routes = message.get_all(ROUTE_HEADER, [])
            if len(routes) > 1:
                log.warning("Egress delivery deferred (queue_route_ambiguous)")
                return "451 4.3.0 Ambiguous queue route"
            route = str(routes[0]).strip() if routes else None
            sender, recipient = envelope.mail_from, envelope.rcpt_tos[0]
            reason = "account_policy_unavailable"
            if sender in ("", "<>"):
                if bindings is None:
                    log.warning("Egress delivery deferred (account_policy_unavailable)")
                    return "451 4.3.0 Return account policy unavailable"
                profile = bindings.bounce_profile(config.profiles, recipient)
                if route is not None and route != profile.id:
                    log.warning("Egress delivery deferred (return_route_mismatch)")
                    return "451 4.3.0 Queue route does not match return account"
                sender = ""
            else:
                used_default_route = route is None
                if used_default_route:
                    route = config.default_profile
                profile = next((p for p in config.profiles if p.id == route), None)
                if not profile:
                    log.warning("Egress delivery deferred (queue_profile_missing)")
                    return "451 4.3.0 Queued profile no longer configured"
                if bindings:
                    bindings.delivery(profile, sender, recipient)
            reason = "queue_message_invalid"
            if ROUTE_HEADER in message:
                del message[ROUTE_HEADER]
            content = message.as_bytes()
            reason = "provider_transport_failed"
            async with self.limit:
                await asyncio.to_thread(
                    self.transport,
                    profile,
                    config.hostname,
                    sender,
                    recipient,
                    content,
                    self.tokens,
                )
            return "250 2.0.0 Upstream accepted message"
        except MessageTooLarge:
            return "552 5.3.4 Message exceeds upstream size limit"
        except smtplib.SMTPRecipientsRefused as exc:
            permanent = all(code >= 500 for code, _ in exc.recipients.values())
            return (
                "550 5.1.1 Upstream rejected recipient"
                if permanent
                else "451 4.3.0 Upstream temporarily unavailable"
            )
        except (smtplib.SMTPDataError, smtplib.SMTPSenderRefused) as exc:
            return (
                "550 5.0.0 Upstream rejected message"
                if exc.smtp_code >= 500
                else "451 4.3.0 Upstream temporarily unavailable"
            )
        except Exception as exc:
            if isinstance(exc, DeliveryPolicyError):
                reason = exc.reason
                if used_default_route and reason == DeliveryPolicyReason.SENDER_DENIED:
                    reason = "sender_denied_default_route"
            elif isinstance(exc, InvalidCredentialFile):
                reason = "provider_credential_invalid"
            elif isinstance(exc, smtplib.SMTPAuthenticationError):
                reason = "provider_authentication_failed"
            log.warning("Egress delivery deferred (%s)", reason)
            return "451 4.3.0 Delivery deferred; retained in queue"
        finally:
            self.active -= 1


class Readiness:
    def __init__(self, configuration, hold=HOLD):
        self.configuration, self.hold = configuration, hold
        self.ready = False

    def status(self, path):
        """Internal start probe, or `/vip`: may this node receive client traffic?

        The start probe ignores the hold. Otherwise an activation would wait for
        the release that only follows its own confirmation.
        """
        return 200 if self.ready and (path != "/vip" or not self.hold.exists()) else 503

    def run(self, stop):
        while not stop.is_set():
            try:
                self.configuration.get()
                with smtplib.SMTP(
                    "127.0.0.1", int(os.environ.get("QUEUE_PORT", "2525")), timeout=2
                ) as smtp:
                    if smtp.noop()[0] != 250:
                        raise RuntimeError("Queue health check failed")
                with smtplib.SMTP(
                    "127.0.0.1",
                    int(os.environ.get("SMTP_LISTEN_PORT", "587")),
                    timeout=2,
                ) as smtp:
                    smtp.ehlo()
                    if not smtp.has_extn("starttls"):
                        raise RuntimeError("Ingress TLS not available")
                self.ready = True
            except Exception:
                self.ready = False
            status = {
                "at": time.time(),
                "state": "ready" if self.ready else "not_ready",
                "revision": self.configuration.revision,
                "node": os.environ.get("NODE_ID", "relay"),
                "ha_mode": os.environ.get("HA_MODE", "single"),
            }
            # postqueue metadata is only counted, never included in the management response.
            try:
                import subprocess

                result = subprocess.run(
                    ["postqueue", "-j"],
                    capture_output=True,
                    text=True,
                    timeout=3,
                    check=True,
                )
                status["queue_count"] = len(result.stdout.splitlines())
            except Exception:
                log.debug("Could not count queued messages")
            try:
                atomic_write(
                    Path(os.environ.get("MAILRELAY_STATUS", "/status")) / "node.json",
                    json.dumps(status),
                )
            except OSError:
                log.warning("Cannot persist node status")
            stop.wait(2)


def main():
    role = os.environ.get("MAILRELAY_ROLE")
    if role not in ("ingress", "egress"):
        raise SystemExit("Explicit ingress or egress role required")
    # Never enable protocol debug: SMTP DATA and authentication must stay private.
    logging.basicConfig(level=logging.WARNING)
    logging.getLogger("mail.log").setLevel(logging.CRITICAL)
    configuration = Configuration("/runtime/active.yml")
    configuration.get()
    ansible = os.environ.get("MANAGEMENT_MODE", "standalone") == "ansible"
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    kwargs = dict(
        data_size_limit=MAX_MESSAGE if role == "ingress" else MAX_EGRESS,
        enable_SMTPUTF8=False,
        auth_exclude_mechanism=["LOGIN", "PLAIN"],
        ready_timeout=10,
    )
    if role == "ingress":
        handler = Ingress(configuration)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain("/run/secrets/smtp.crt", "/run/secrets/smtp.key")
        controller = Controller(
            handler,
            hostname="0.0.0.0",
            port=587,
            tls_context=context,
            require_starttls=True,
            **kwargs,
        )
    else:
        from .bindings import PolicyResolver

        handler = Egress(configuration, revisions=Revisions() if ansible else None)
        if ansible:
            handler.revisions.get()
        else:
            handler.bindings = PolicyResolver()
            handler.bindings.check(configuration.get())
        controller = Controller(handler, hostname="127.0.0.1", port=2526, **kwargs)
    controller.start()
    if role == "ingress":
        readiness = Readiness(configuration)
        threading.Thread(target=readiness.run, args=(stop,), daemon=True).start()

        class Health(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(readiness.status(self.path))
                self.end_headers()
                body = {"revision": configuration.revision}
                self.wfile.write(json.dumps(body).encode())

            def log_message(self, *args):
                pass

        health = ThreadingHTTPServer(("127.0.0.1", 8081), Health)
        threading.Thread(target=health.serve_forever, daemon=True).start()
    stop.wait()
    if role == "ingress":
        handler.accepting = False
        health.shutdown()
    deadline = time.monotonic() + 180
    while handler.active and time.monotonic() < deadline:
        time.sleep(0.1)
    controller.stop()


if __name__ == "__main__":
    main()
