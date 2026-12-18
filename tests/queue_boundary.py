"""CI only: prove that every accepted boundary message passes real Postfix.

Runs in the worker image and shares the network namespace of the queue image.
All data is synthetic; the egress transport only records what it would send.
"""

import asyncio
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace

from aiosmtpd.controller import Controller

from app.config import Config, dump
from app.smtp import (
    MAX_EGRESS,
    MAX_HANDOFF,
    Configuration,
    Egress,
    Ingress,
    prepare_message,
)

CONFIG = Config.model_validate(
    {
        "hostname": "relay.example.org",
        "default_profile": "smtp",
        "profiles": [
            {"id": "smtp", "name": "T", "kind": "smtp", "server": "smtp.example.org"}
        ],
        "hosts": [
            {
                "id": "host",
                "name": "Host",
                "networks": ["127.0.0.1/32"],
                "sender": "host@example.org",
                "profile": "smtp",
            }
        ],
    }
)


def message(line, size, marker):
    header = f"Subject: {marker}\r\n\r\n".encode()
    host = CONFIG.hosts[0]
    space = size - len(prepare_message(header, host, CONFIG, "127.0.0.1"))
    count = space // len(line) - 1
    rest = space - count * len(line)
    return header + line * count + b"y" * (rest - 2) + b"\r\n"


def main():
    path = Path(tempfile.mkdtemp()) / "active.yml"
    path.write_text(dump(CONFIG))
    hold = path.with_name("hold")
    delivered = {}

    def transport(profile, hostname, sender, recipient, content, tokens):
        subject = content.split(b"Subject: ", 1)[1].split(b"\r\n", 1)[0].decode()
        delivered[subject] = len(content)

    configuration = Configuration(path)
    controller = Controller(
        Egress(configuration, transport, hold=hold),
        hostname="127.0.0.1",
        port=2526,
        data_size_limit=MAX_EGRESS,
        ready_timeout=10,
    )
    controller.start()
    ingress = Ingress(configuration, hold=hold)

    def submit(content):
        envelope = SimpleNamespace(
            mail_from="host@example.org",
            rcpt_tos=["sink@example.org"],
            original_content=content,
        )
        session = SimpleNamespace(peer=("127.0.0.1", 1))
        return asyncio.run(ingress.handle_DATA(None, session, envelope))

    expected = set()
    for name, line in {
        "text": b"x" * 70 + b"\r\n",
        "long": b"x" * 990 + b"\r\n",
        "dots": b".\r\n",
    }.items():
        for difference in (-1, 0, 1):
            marker = f"{name}{difference:+d}"
            result = submit(message(line, MAX_HANDOFF + difference, marker))
            print(marker, result)
            assert result.startswith("552 5.3.4" if difference > 0 else "250"), result
            if difference <= 0:
                expected.add(marker)
    deadline = time.monotonic() + 180
    while set(delivered) != expected and time.monotonic() < deadline:
        time.sleep(1)
    assert set(delivered) == expected, (delivered, expected)
    os.environ["QUEUE_PORT"] = "2599"
    assert submit(b"Subject: outage\r\n\r\nb\r\n").startswith("451")
    controller.stop()
    print("PASS: boundary messages reached egress:", delivered)


if __name__ == "__main__":
    main()
