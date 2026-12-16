"""Immutable policy/configuration pairs for Ansible-owned stacks.

`current` is a relative symlink. Resolve it exactly once per operation and read
both files below the resolved directory, so a switch cannot mix two revisions.
"""

import hashlib
import json
import os
import re
import sys
from pathlib import Path

from .bindings import Bindings
from .config import dump, load_document, parse, revision

CONFIG_NAME = "mailrelay.yml"
POLICY_NAME = "accounts.yml"
HOLD = Path("/runtime/hold")
REFERENCE = re.compile(r"revisions/([0-9a-f]{64})")


def pair_id(config_text, policy_text):
    digests = [revision(config_text), revision(policy_text)]
    return hashlib.sha256("\n".join(digests).encode()).hexdigest()


class Pair:
    def __init__(self, config_text, policy_text):
        self.id = pair_id(config_text, policy_text)
        self.config = parse(config_text)
        self.bindings = Bindings.model_validate(load_document(policy_text))
        self.bindings.check(self.config)
        self.runtime = dump(self.config)


def read_file(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor) as stream:
        text = stream.read(131073)
    if len(text.encode()) > 131072:
        raise ValueError("Revision file too large")
    return text


class Revisions:
    def __init__(self, root=Path("/policy")):
        self.root = Path(root)
        self.pair = None

    def get(self):
        match = REFERENCE.fullmatch(os.readlink(self.root / "current"))
        if not match:
            raise ValueError("Invalid revision reference")
        # Revision directories are immutable, so a verified pair can be reused.
        pair = self.pair
        if pair is None or pair.id != match[1]:
            directory = self.root / "revisions" / match[1]
            pair = Pair(
                read_file(directory / CONFIG_NAME), read_file(directory / POLICY_NAME)
            )
            if pair.id != match[1]:
                raise ValueError("Revision content mismatch")
            self.pair = pair
        return pair


def confirm(role, expected):
    """Check the revision seen by one running service, inside its container."""
    if role == "broker":
        pair = Revisions().get()
        runtime = Path("/runtime/active.yml").read_text()
        ready = Path("/ipc/activate.sock").is_socket() and runtime == pair.runtime
        return ready and pair.id == expected
    if role == "relay":
        import urllib.request

        with urllib.request.urlopen("http://127.0.0.1:8081", timeout=3) as response:
            return json.load(response)["revision"] == expected
    if role == "egress":
        import smtplib

        with smtplib.SMTP("127.0.0.1", 2526, timeout=3) as smtp:
            code, reply = smtp.noop()
        return code == 250 and reply.decode().split()[-1] == expected
    raise ValueError("Unknown role")


if __name__ == "__main__":
    try:
        confirmed = confirm(*sys.argv[1:])
    except Exception as exc:
        raise SystemExit("Revision not confirmed (" + type(exc).__name__ + ")") from exc
    if not confirmed:
        raise SystemExit("Revision not confirmed")
