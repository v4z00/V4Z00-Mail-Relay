"""CI only: run the server role against real containers on a disposable host.

Needs root, Docker and ansible-core. It creates and removes its own project and
refuses to run when the project or its directory exists already.
"""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

SOURCE = Path(__file__).resolve().parent.parent
ROOT = Path("/opt/v4z00-mailrelay-ci")
PROJECT = "v4z00-mailrelay-ci"
COMPOSE = [
    "docker",
    "compose",
    "-p",
    PROJECT,
    "-f",
    "compose.yml",
    "-f",
    "compose.hostdata.yml",
]
PROFILE = {
    "id": "smtp",
    "name": "Synthetic",
    "kind": "smtp",
    "server": "smtp.invalid",
    "port": 587,
    "security": "starttls",
}


def compose(*arguments, **options):
    return subprocess.run(
        [*COMPOSE, *arguments],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=options.pop("check", True),
        **options,
    )


def provision():
    secrets = ROOT / "secrets"
    secrets.mkdir(parents=True)
    key, certificate = secrets / "smtp.key", secrets / "smtp.crt"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2"]
        + ["-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost"]
        + ["-keyout", str(key), "-out", str(certificate)],
        check=True,
        capture_output=True,
    )
    for path in (key, certificate):
        os.chown(path, 11003, 11010)
        path.chmod(0o600)


def deploy(mode, sender, source=SOURCE, allowed=("one@example.org", "two@example.org")):
    variables = {
        "mailrelay_server_root": str(ROOT),
        "mailrelay_server_source_dir": str(source),
        "mailrelay_server_management_mode": mode,
        "mailrelay_server_web_enabled": False,
        "mailrelay_server_node_id": "ci",
        "mailrelay_server_apply": True,
        "mailrelay_server_accounts": [
            {
                "profile": PROFILE,
                "networks": ["127.0.0.1/32"],
                "senders": list(allowed),
                "recipients": [],
            }
        ],
        "mailrelay_server_configuration": {
            "schema_version": 1,
            "hostname": "relay.example.org",
            "default_profile": "smtp",
            "profiles": [PROFILE],
            "hosts": [
                {
                    "id": "local",
                    "name": "Local",
                    "networks": ["127.0.0.1/32"],
                    "sender": sender,
                    "profile": "smtp",
                }
            ],
        },
    }
    with tempfile.TemporaryDirectory() as temporary:
        play = Path(temporary) / "play.yml"
        play.write_text(
            json.dumps(
                [
                    {
                        "hosts": "localhost",
                        "connection": "local",
                        "gather_facts": True,
                        "vars": variables,
                        "roles": ["mailrelay_server"],
                    }
                ]
            )
        )
        result = subprocess.run(
            ["ansible-playbook", "-i", "localhost,", str(play)],
            env={
                **os.environ,
                "ANSIBLE_ROLES_PATH": str(SOURCE / "ansible/roles"),
                "COMPOSE_PROJECT_NAME": PROJECT,
            },
            text=True,
            capture_output=True,
            check=False,
        )
    print(result.stdout[-2500:], result.stderr[-1500:], flush=True)
    return result


def evidence():
    directory = (ROOT / "policy/current").resolve()
    return directory.name, {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in directory.iterdir()
    }


def containers():
    return subprocess.check_output(
        [
            "docker",
            "ps",
            "-aq",
            "--filter",
            f"label=com.docker.compose.project={PROJECT}",
        ],
        text=True,
    ).split()


def confirmed():
    identifier = evidence()[0]
    for service in ("broker", "egress"):
        command = ["python", "-m", "app.revisions", service, identifier]
        compose("exec", "-T", service, *command)
    assert not (ROOT / "runtime/hold").exists()


def queued():
    return len(compose("exec", "-T", "queue", "postqueue", "-j").stdout.splitlines())


def cleanup():
    compose("down", "--volumes", "--timeout", "10")
    shutil.rmtree(ROOT)


def managed():
    provision()
    assert deploy("ansible", "outside@example.org").returncode
    assert not (ROOT / "policy/current").is_symlink()
    assert not (ROOT / "compose.yml").exists() and not containers()
    assert deploy("ansible", "one@example.org").returncode == 0
    confirmed()
    first = evidence()
    # The provider name cannot resolve, so the message stays in the real queue.
    compose(
        *("exec", "-T", "relay", "python", "-m", "tools.pilot_message"),
        input=json.dumps(
            {"recipient": "a@example.org", "message_id": "<1@ci.invalid>"}
        ),
    )
    assert queued() == 1
    running = containers()
    assert deploy("ansible", "outside@example.org").returncode
    assert evidence() == first and containers() == running
    repeated = deploy("ansible", "one@example.org")
    assert repeated.returncode == 0 and evidence() == first
    assert '"switched": false' in repeated.stdout
    with tempfile.TemporaryDirectory() as temporary:
        broken = Path(temporary) / "source"
        shutil.copytree(SOURCE, broken, ignore=shutil.ignore_patterns(".git", ".venv"))
        module = broken / "app/smtp.py"
        module.write_text(
            module.read_text().replace(
                'if role == "ingress":',
                'if role == "egress":\n        raise SystemExit(1)\n    if role == "ingress":',
                1,
            )
        )
        failed = deploy("ansible", "two@example.org", broken)
    assert failed.returncode and "previous release restored" in failed.stdout
    assert evidence() == first and queued() == 1
    confirmed()
    assert deploy("ansible", "two@example.org").returncode == 0
    confirmed()
    assert evidence()[0] != first[0] and queued() == 1
    cleanup()
    print("PASS: managed activation, rejection, rollback and queue retention")


def standalone():
    provision()
    files = ["policy/accounts.yml", "data/config/draft.yml", "managed/active.yml"]
    assert deploy("standalone", "outside@example.org").returncode
    assert not any((ROOT / name).exists() for name in files) and not containers()
    assert deploy("standalone", "one@example.org").returncode == 0
    for name in files[:2]:
        with (ROOT / name).open("a") as stream:
            stream.write("# local change\n")
    before = [(ROOT / name).read_bytes() for name in files]
    assert deploy("standalone", "two@example.org").returncode == 0
    assert [(ROOT / name).read_bytes() for name in files] == before
    cleanup()
    print("PASS: standalone seed and upgrade keep policy and draft")


if __name__ == "__main__":
    if (
        os.environ.get("CI") != "true"
        or os.geteuid() != 0
        or ROOT.exists()
        or containers()
    ):
        sys.exit("Only for a disposable CI host without an existing test stack")
    managed()
    standalone()
