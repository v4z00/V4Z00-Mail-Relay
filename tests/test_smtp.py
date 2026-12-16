import asyncio
import ipaddress
import smtplib
import socket
import ssl
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from email import policy
from email.parser import BytesParser
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from aiosmtpd.controller import Controller
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from app.bindings import PolicyResolver, profile_digest
from app.config import Profile, dump
from app.revisions import Revisions, pair_id
from app.smtp import (
    MAX_HANDOFF,
    MAX_RECIPIENTS,
    Configuration,
    Egress,
    Ingress,
    MessageTooLarge,
    Readiness,
    Tokens,
    deliver,
    prepare_message,
)


def test_sender_and_route_spoofing_are_replaced(config):
    content = b"From: spoof@example.org\r\nSender: another@example.org\r\nX-V4Z00-Route: malicious\r\nBcc: hidden@example.org\r\nSubject: Test\r\n\r\nBody\r\n"
    raw = prepare_message(content, config.hosts[0], config, "127.0.0.1")
    msg = BytesParser(policy=policy.SMTP).parsebytes(raw)
    assert str(msg["From"]) == "host@example.org"
    assert msg["Sender"] is None and msg["Bcc"] is None
    assert msg.get_all("X-V4Z00-Route") == ["smtp"]
    assert msg.get_payload() == "Body\r\n"


@pytest.fixture
def tls(tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(datetime.now(timezone.utc) - timedelta(minutes=1))
        .not_valid_after(datetime.now(timezone.utc) + timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName(
                [
                    x509.DNSName("localhost"),
                    x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
                ]
            ),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    crt, private = tmp_path / "test.crt", tmp_path / "test.key"
    crt.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    private.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(crt, private)
    client = ssl.create_default_context(cafile=str(crt))
    return server, client


@pytest.fixture
def smtp_server(tmp_path, text, tls):
    path = tmp_path / "active.yml"
    path.write_text(text)
    messages = []
    handler = Ingress(Configuration(path), lambda *args: messages.append(args))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    controller = Controller(
        handler,
        hostname="127.0.0.1",
        port=port,
        tls_context=tls[0],
        require_starttls=True,
        enable_SMTPUTF8=False,
    )
    controller.start()
    yield port, handler, messages, path
    controller.stop()


def test_real_smtp_requires_tls_and_waits_for_queue(smtp_server, tls):
    port, handler, messages, _ = smtp_server
    with smtplib.SMTP("127.0.0.1", port, timeout=5) as smtp:
        smtp.ehlo()
        assert smtp.mail("original@example.org")[0] == 530
        smtp.starttls(context=tls[1])
        smtp.sendmail(
            "original@example.org",
            ["to@example.org"],
            b"From: original@example.org\r\nSubject: test\r\n\r\nbody",
        )
    assert len(messages) == 1 and messages[0][0] == "host@example.org"


def test_queue_failure_returns_retryable_status(smtp_server, tls):
    port, handler, messages, _ = smtp_server

    def fail(*args):
        raise OSError("synthetic queue outage")

    handler.queue = fail
    with smtplib.SMTP("127.0.0.1", port, timeout=5) as smtp:
        smtp.starttls(context=tls[1])
        with pytest.raises(smtplib.SMTPDataError) as caught:
            smtp.sendmail("a@example.org", ["b@example.org"], "Subject: test\n\nbody")
        assert caught.value.smtp_code == 451
    assert not messages


def test_unknown_host_is_not_an_open_relay(smtp_server, tls, config):
    port, _, _, path = smtp_server
    config.hosts = []
    path.write_text(dump(config))
    with smtplib.SMTP("127.0.0.1", port, timeout=5) as smtp:
        smtp.starttls(context=tls[1])
        smtp.ehlo()
        assert smtp.mail("a@example.org")[0] == 550


def test_null_envelope_sender_is_preserved(smtp_server, tls):
    port, _, messages, _ = smtp_server
    with smtplib.SMTP("127.0.0.1", port, timeout=5) as smtp:
        smtp.starttls(context=tls[1])
        smtp.sendmail("", ["b@example.org"], "Subject: DSN\n\nbody")
    assert messages[0][0] == ""


def test_egress_one_recipient_and_route_removal(tmp_path, text):
    path = tmp_path / "config.yml"
    path.write_text(text)
    captured = []
    handler = Egress(Configuration(path), lambda *args: captured.append(args))
    envelope = SimpleNamespace(
        rcpt_tos=[],
        mail_from="a@example.org",
        original_content=b"X-V4Z00-Route: smtp\r\nSubject: Test\r\n\r\nbody",
    )

    async def flow():
        assert (
            await handler.handle_RCPT(None, None, envelope, "b@example.org", [])
        ).startswith("250")
        assert (
            await handler.handle_RCPT(None, None, envelope, "c@example.org", [])
        ).startswith("452")
        assert (await handler.handle_DATA(None, None, envelope)).startswith("250")

    asyncio.run(flow())
    assert b"X-V4Z00-Route" not in captured[0][4]


@pytest.mark.parametrize(
    "failure",
    [
        TimeoutError(),
        smtplib.SMTPAuthenticationError(535, b"synthetic"),
        ssl.SSLError("synthetic"),
    ],
)
def test_transient_egress_keeps_mail_queued(tmp_path, text, failure):
    path = tmp_path / "config.yml"
    path.write_text(text)

    def fail(*args):
        raise failure

    handler = Egress(Configuration(path), fail)
    envelope = SimpleNamespace(
        mail_from="a@example.org",
        rcpt_tos=["b@example.org"],
        original_content=b"Subject: Test\r\n\r\nbody",
    )
    assert asyncio.run(handler.handle_DATA(None, None, envelope)).startswith("451")


def test_outgoing_starttls_is_mandatory(config, monkeypatch):
    connection = MagicMock()
    smtp = connection.return_value.__enter__.return_value
    smtp.starttls.side_effect = smtplib.SMTPNotSupportedError("no TLS")
    monkeypatch.setattr("app.smtp.smtplib.SMTP", connection)
    with pytest.raises(smtplib.SMTPNotSupportedError):
        deliver(
            config.profiles[0],
            config.hostname,
            "a@example.org",
            "b@example.org",
            b"body",
            Tokens(),
        )
    smtp.sendmail.assert_not_called()


def ingress_result(config, tmp_path, content, queue):
    path = tmp_path / "active.yml"
    path.write_text(dump(config))
    envelope = SimpleNamespace(
        mail_from="a@example.org", rcpt_tos=["b@example.org"], original_content=content
    )
    session = SimpleNamespace(peer=("127.0.0.1", 1))
    handler = Ingress(Configuration(path), queue, hold=tmp_path / "hold")
    return asyncio.run(handler.handle_DATA(None, session, envelope))


@pytest.mark.parametrize("line", [b"x" * 70 + b"\r\n", b".dot\r\n", b".\r\n"])
@pytest.mark.parametrize("difference", [-1, 0, 1])
def test_handoff_limit_includes_rewritten_headers(config, tmp_path, line, difference):
    header = b"Subject: " + b"word " * 40 + b"\r\n\r\n"
    overhead = len(prepare_message(header, config.hosts[0], config, "127.0.0.1"))
    space = MAX_HANDOFF + difference - overhead
    lines = space // len(line) - 1
    rest = space - lines * len(line)
    content = header + line * lines + b"y" * (rest - 2) + b"\r\n"
    queued = []
    result = ingress_result(
        config, tmp_path, content, lambda *args: queued.append(args[2])
    )
    if difference > 0:
        assert result.startswith("552 5.3.4") and not queued
    else:
        assert result.startswith("250") and len(queued[0]) == MAX_HANDOFF + difference


@pytest.mark.parametrize("code,expected", [(552, "552 5.3.4"), (452, "451")])
def test_queue_size_rejection_is_permanent(config, tmp_path, code, expected):
    def refuse(*args):
        raise smtplib.SMTPSenderRefused(code, b"synthetic", "a@example.org")

    result = ingress_result(config, tmp_path, b"Subject: t\r\n\r\nb\r\n", refuse)
    assert result.startswith(expected)


def test_hold_defers_ingress_and_egress(config, tmp_path):
    hold = tmp_path / "hold"
    hold.touch()
    queued = []
    result = ingress_result(
        config, tmp_path, b"Subject: t\r\n\r\nb", lambda *args: queued.append(args)
    )
    handler = Egress(None, lambda *args: queued.append(args), hold=hold)
    assert result.startswith("451") and not queued
    assert asyncio.run(handler.handle_DATA(None, None, None)).startswith("451")
    assert not queued


class Provider:
    """SMTP provider that announces its real SIZE only under TLS."""

    def __init__(self):
        self.mail, self.received = 0, []

    async def handle_EHLO(self, server, session, envelope, hostname, responses):
        session.host_name = hostname
        if not session.ssl:
            responses = [r for r in responses if "SIZE" not in r]
            responses.insert(1, "250-SIZE 10")
        return responses

    async def handle_MAIL(self, server, session, envelope, address, options):
        self.mail += 1
        envelope.mail_from = address
        return "250 OK"

    async def handle_DATA(self, server, session, envelope):
        self.received.append(envelope.original_content)
        return "250 OK"


@pytest.mark.parametrize("mode", ["ansible", "standalone"])
def test_egress_null_sender_uses_only_unique_return_account(
    config, tls, monkeypatch, tmp_path, mode
):
    import yaml

    class ReturnProvider(Provider):
        async def handle_DATA(self, server, session, envelope):
            self.received.append(
                (envelope.mail_from, envelope.rcpt_tos, envelope.original_content)
            )
            return "250 OK"

    def listen(stack, handler, **kwargs):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        controller = Controller(handler, hostname="127.0.0.1", port=port, **kwargs)
        controller.start()
        stack.callback(controller.stop)
        return port

    def submit(port, sender, recipient, content, expected):
        with smtplib.SMTP("127.0.0.1", port, timeout=5) as smtp:
            smtp.ehlo()
            assert smtp.mail(sender)[0] == 250
            assert smtp.rcpt(recipient)[0] == 250
            assert smtp.data(content)[0] == expected

    monkeypatch.setattr("app.smtp.ssl.create_default_context", lambda: tls[1])
    back, shared = "return@example.org", "shared@example.org"
    restricted, unknown = "restricted@example.org", "unknown@example.org"
    normal_sender, normal_recipient = "host@example.org", "normal@example.org"
    body = (
        b"From: return@example.org\r\nTo: return@example.org\r\n"
        b"Subject: Loopback probe\r\n\r\nbody"
    )
    with ExitStack() as stack:
        default, returns = ReturnProvider(), ReturnProvider()
        default_port = listen(stack, default, tls_context=tls[0], require_starttls=True)
        return_port = listen(stack, returns, tls_context=tls[0], require_starttls=True)
        config.profiles[0].server = "localhost"
        config.profiles[0].port = default_port
        return_profile = Profile(
            id="returns",
            name="Return account",
            kind="smtp",
            server="localhost",
            port=return_port,
        )
        config.profiles.append(return_profile)
        accounts = [
            {
                "profile": config.profiles[0].model_dump(),
                "networks": ["127.0.0.1/32"],
                "senders": [normal_sender, shared],
            },
            {
                "profile": return_profile.model_dump(),
                "networks": ["127.0.0.1/32"],
                "senders": [back, shared, restricted],
                "recipients": [back, unknown],
            },
        ]
        hold = tmp_path / "hold"
        if mode == "ansible":
            texts = dump(config), yaml.safe_dump({"accounts": accounts})
            identifier = pair_id(*texts)
            target = tmp_path / "revisions" / identifier
            target.mkdir(parents=True)
            for name, text in zip(
                ("mailrelay.yml", "accounts.yml"), texts, strict=True
            ):
                (target / name).write_text(text)
            (tmp_path / "current").symlink_to("revisions/" + identifier)
            handler = Egress(None, revisions=Revisions(tmp_path), hold=hold)
        else:
            active = tmp_path / "active.yml"
            active.write_text(dump(config))
            policy_path = tmp_path / "accounts.yml"
            policy_path.write_text(yaml.safe_dump({"accounts": accounts[:1]}))
            version = tmp_path / "account-versions" / return_profile.id
            version.mkdir(parents=True)
            (version / (profile_digest(return_profile) + ".yml")).write_text(
                yaml.safe_dump(accounts[1])
            )
            handler = Egress(Configuration(active), hold=hold)
            handler.bindings = PolicyResolver(policy_path)

        egress = listen(stack, handler)
        for recipient, headers in (
            (unknown, b""),  # A recipient allowlist entry alone confers no ownership.
            (unknown, b"X-V4Z00-Route: returns\r\n"),
            (restricted, b""),
            (restricted, b"X-V4Z00-Route: returns\r\n"),
            (shared, b""),
            (shared, b"X-V4Z00-Route: smtp\r\n"),
            (back, b"X-V4Z00-Route: smtp\r\n"),
            (back, b"X-V4Z00-Route: removed\r\n"),
            (back, b"X-V4Z00-Route:\r\n"),
            (back, b"X-V4Z00-Route: returns\r\nX-V4Z00-Route: returns\r\n"),
        ):
            submit(egress, "", recipient, headers + body, 451)
            submit(egress, "", recipient, headers + body, 451)
        submit(egress, unknown, normal_recipient, body, 451)
        assert default.mail == returns.mail == 0

        submit(egress, "", back, body, 250)
        assert returns.mail == len(returns.received) == 1
        submit(egress, "", back, b"X-V4Z00-Route: returns\r\n" + body, 250)
        assert returns.mail == len(returns.received) == 2
        # aiosmtpd presents '<>' on the wire. Exercise the empty-string form too.
        envelope = SimpleNamespace(mail_from="", rcpt_tos=[back], original_content=body)
        assert asyncio.run(handler.handle_DATA(None, None, envelope)).startswith("250")
        submit(egress, "", normal_sender, body, 250)  # Existing empty recipient list.
        submit(egress, normal_sender, normal_recipient, body, 250)

        assert returns.mail == len(returns.received) == 3
        assert default.mail == len(default.received) == 2
        assert [(sender, recipients) for sender, recipients, _ in returns.received] == [
            ("<>", [back]),
        ] * 3
        assert [(sender, recipients) for sender, recipients, _ in default.received] == [
            ("<>", [normal_sender]),
            (normal_sender, [normal_recipient]),
        ]
        for _, _, content in returns.received + default.received:
            assert b"X-V4Z00-Route" not in content


def test_egress_null_sender_without_policy_does_not_attempt_delivery(config, tmp_path):
    transport = MagicMock()
    handler = Egress(
        SimpleNamespace(get=lambda: config), transport, hold=tmp_path / "hold"
    )
    envelope = SimpleNamespace(
        mail_from="<>", rcpt_tos=["host@example.org"], original_content=b"\r\n"
    )
    assert asyncio.run(handler.handle_DATA(None, None, envelope)).startswith("451")
    transport.assert_not_called()


@pytest.mark.parametrize("difference", [-1, 0, 1])
def test_provider_size_is_checked_after_tls_without_data(
    config, tls, monkeypatch, tmp_path, difference
):
    provider = Provider()
    limit = 4096
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    controller = Controller(
        provider,
        hostname="127.0.0.1",
        port=port,
        tls_context=tls[0],
        require_starttls=True,
        data_size_limit=limit,
    )
    monkeypatch.setattr("app.smtp.ssl.create_default_context", lambda: tls[1])
    config.profiles[0].server = "localhost"
    config.profiles[0].port = port
    path = tmp_path / "active.yml"
    path.write_text(dump(config))
    # The internal route header must not count against the provider limit.
    final = b"Subject: size\r\n\r\n"
    space = limit + difference - len(final)
    lines = space // 64 - 1
    final += (b"x" * 62 + b"\r\n") * lines
    final += b"y" * (space - lines * 64 - 2) + b"\r\n"
    envelope = SimpleNamespace(
        mail_from="a@example.org",
        rcpt_tos=["b@example.org"],
        original_content=b"X-V4Z00-Route: smtp\r\n" + final,
    )
    handler = Egress(Configuration(path), hold=tmp_path / "hold")
    controller.start()
    try:
        result = asyncio.run(handler.handle_DATA(None, None, envelope))
    finally:
        controller.stop()
    if difference > 0:
        assert result.startswith("552 5.3.4")
        assert provider.mail == 0 and not provider.received
    else:
        assert result.startswith("250") and provider.received == [final]


@pytest.mark.parametrize("announced", ["", "0", "invalid"])
def test_unusable_provider_size_is_ignored(config, monkeypatch, announced):
    connection = MagicMock()
    smtp = connection.return_value.__enter__.return_value
    smtp.esmtp_features = {"size": announced}
    smtp.sendmail.return_value = {}
    monkeypatch.setattr("app.smtp.smtplib.SMTP", connection)
    arguments = (config.profiles[0], "relay.example.org", "a@b", "c@d", b"body")
    deliver(*arguments, Tokens())
    smtp.sendmail.assert_called_once()
    smtp.esmtp_features = {"size": "3"}
    with pytest.raises(MessageTooLarge):
        deliver(*arguments, Tokens())


def test_egress_reads_one_revision_and_reports_it(config, tmp_path):
    import yaml

    account = {
        "profile": config.profiles[0].model_dump(),
        "networks": ["127.0.0.1/32"],
        "senders": ["host@example.org"],
    }
    texts = dump(config), yaml.safe_dump({"accounts": [account]})
    identifier = pair_id(*texts)
    directory = tmp_path / "revisions" / identifier
    directory.mkdir(parents=True)
    for name, text in zip(("mailrelay.yml", "accounts.yml"), texts, strict=True):
        (directory / name).write_text(text)
    (tmp_path / "current").symlink_to("revisions/" + identifier)
    sent = []
    handler = Egress(
        None,
        lambda *args: sent.append(args),
        revisions=Revisions(tmp_path),
        hold=tmp_path / "hold",
    )
    assert asyncio.run(handler.handle_NOOP(None, None, None, "")).endswith(identifier)
    envelope = SimpleNamespace(
        mail_from="other@example.org",
        rcpt_tos=["b@example.org"],
        original_content=b"Subject: t\r\n\r\nb",
    )
    assert asyncio.run(handler.handle_DATA(None, None, envelope)).startswith("451")
    envelope.mail_from = "host@example.org"
    assert asyncio.run(handler.handle_DATA(None, None, envelope)).startswith("250")
    assert len(sent) == 1
    (tmp_path / "current").unlink()
    assert asyncio.run(handler.handle_NOOP(None, None, None, "")).startswith("451")


def test_hold_blocks_only_the_vip_probe(tmp_path):
    readiness = Readiness(None, hold=tmp_path / "hold")
    assert readiness.status("/") == readiness.status("/vip") == 503
    readiness.ready = True
    assert readiness.status("/") == readiness.status("/vip") == 200
    (tmp_path / "hold").touch()
    assert readiness.status("/") == 200 and readiness.status("/vip") == 503
    assert "8081/vip " in Path("docker/check-relay.sh").read_text()


class LocalQueue:
    def __init__(self):
        self.refusal, self.queued = None, []

    async def handle_RCPT(self, server, session, envelope, address, options):
        if self.refusal and address.startswith("refused"):
            return self.refusal
        envelope.rcpt_tos.append(address)
        return "250 OK"

    async def handle_DATA(self, server, session, envelope):
        self.queued.append(list(envelope.rcpt_tos))
        return "250 OK"


@pytest.mark.parametrize(
    "refusal,expected", [("452 4.3.1", "451"), ("550 5.1.1", "550")]
)
@pytest.mark.parametrize("position", [0, 1, 2])
def test_mixed_recipients_are_queued_completely_or_not_at_all(
    config, tmp_path, monkeypatch, refusal, expected, position
):
    queue = LocalQueue()
    queue.refusal = refusal + " synthetic"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    monkeypatch.setenv("QUEUE_PORT", str(port))
    path = tmp_path / "active.yml"
    path.write_text(dump(config))
    recipients = ["one@example.org", "two@example.org"]
    recipients.insert(position, "refused@example.org")
    envelope = SimpleNamespace(
        mail_from="a@example.org",
        rcpt_tos=recipients,
        original_content=b"Subject: t\r\n\r\n.b\r\n",
    )
    session = SimpleNamespace(peer=("127.0.0.1", 1))
    handler = Ingress(Configuration(path), hold=tmp_path / "hold")
    controller = Controller(queue, hostname="127.0.0.1", port=port)
    controller.start()
    try:
        first = asyncio.run(handler.handle_DATA(None, session, envelope))
        assert first.startswith(expected) and not queue.queued
        # The client retries the whole message after the queue has recovered.
        queue.refusal = None
        retry = asyncio.run(handler.handle_DATA(None, session, envelope))
    finally:
        controller.stop()
    assert retry.startswith("250") and queue.queued == [recipients]


def test_recipients_beyond_the_queue_limit_are_deferred_before_data(config):
    envelope = SimpleNamespace(rcpt_tos=["a@example.org"] * (MAX_RECIPIENTS - 1))
    handler = Ingress(None)

    def recipient():
        call = handler.handle_RCPT(None, None, envelope, "b@example.org", [])
        return asyncio.run(call)[:3]

    assert [recipient(), recipient()] == ["250", "452"]
    assert len(envelope.rcpt_tos) == MAX_RECIPIENTS
