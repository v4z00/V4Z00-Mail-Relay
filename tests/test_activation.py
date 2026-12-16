import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys

import pytest
import yaml

from app.config import dump
from app.revisions import Revisions
from app.validate_operator import main as validate_operator

SOURCE = Path.cwd()
COMPOSE = ["docker", "compose", "-f", "compose.yml", "-f", "compose.hostdata.yml"]


def policy_text(config, **changes):
    account = {
        "profile": config.profiles[0].model_dump(),
        "networks": ["127.0.0.1/32"],
        "senders": ["host@example.org", "next@example.org"],
        "recipients": [],
        **changes,
    }
    return yaml.safe_dump({"accounts": [account]})


class Host:
    def __init__(self, path):
        self.root, self.docker = path / "stack", path / "docker"
        for name in ("policy", "managed", "runtime", "status", "data/config"):
            (self.root / name).mkdir(parents=True)
        self.docker.mkdir()
        binary = path / "bin"
        binary.mkdir()
        (binary / "docker").write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{SOURCE}/tests/fake_docker.py" "$@"\n'
        )
        (binary / "docker").chmod(0o755)
        self.env = {
            **os.environ,
            "PATH": f"{binary}:{os.environ['PATH']}",
            "FAKE_DOCKER": str(self.docker),
            "FAKE_SOURCE": str(SOURCE),
        }

    def call(self, action, pair=None, token="one", options=()):
        command = [sys.executable, str(SOURCE / "tools/activate_revision.py"), action]
        command += ["--root", str(self.root), "--token", token, *options, "--"]
        return subprocess.run(
            command + COMPOSE,
            input=json.dumps(pair) if pair else None,
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )

    def deploy(self, config, policy, release="new"):
        prepared = self.call("prepare")
        assert prepared.returncode == 0, prepared.stderr
        (self.root / "compose.yml").write_text(release)
        return self.call("apply", {"config": config, "policy": policy})

    def current(self):
        return Revisions(self.root / "policy").get().id

    def state(self):
        return json.loads((self.docker / "state.json").read_text())

    def held(self):
        return (self.root / "runtime/hold").exists()

    def log(self):
        return (self.docker / "log").read_text().splitlines()

    def evidence(self):
        link = (self.root / "policy/current").resolve()
        return os.readlink(self.root / "policy/current"), {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in link.iterdir()
        }


@pytest.fixture
def host(tmp_path, monkeypatch):
    # Confirmation retries would only slow down the deliberate failures.
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    return Host(tmp_path)


@pytest.fixture
def pairs(config):
    second = config.model_copy(deep=True)
    second.hosts[0].sender = "next@example.org"
    return (dump(config), policy_text(config)), (dump(second), policy_text(config))


def test_pair_switch_is_confirmed_and_repeated_apply_does_not_switch(host, pairs):
    first, second = pairs
    result = host.deploy(*first)
    assert result.returncode == 0 and json.loads(result.stdout)["switched"]
    one = host.current()
    again = host.deploy(*first)
    assert again.returncode == 0 and not json.loads(again.stdout)["switched"]
    assert host.current() == one
    assert host.deploy(*second).returncode == 0
    assert host.current() == host.state()["loaded"] != one
    assert host.state()["held"] and not host.held()
    assert (host.root / "managed/active.yml").read_text() == second[0]


def invalid_pairs(config, policy):
    account = yaml.safe_load(policy)["accounts"][0]
    network, sender, profile = (config.model_copy(deep=True) for _ in range(3))
    network.hosts[0].networks = ["192.0.2.0/24"]
    sender.hosts[0].sender = "other@example.org"
    profile.profiles[0].server = "other.example.org"
    return {
        "yaml": ("hostname: [", policy),
        "duplicate": (dump(config), yaml.safe_dump({"accounts": [account, account]})),
        "binding": (dump(profile), policy),
        "network": (dump(network), policy),
        "sender": (dump(sender), policy),
    }


@pytest.mark.parametrize("case", ["yaml", "duplicate", "binding", "network", "sender"])
def test_invalid_pair_fails_before_activation(host, pairs, config, case):
    assert host.deploy(*pairs[0]).returncode == 0
    before, steps = host.evidence(), host.log()
    result = host.deploy(*invalid_pairs(config, pairs[0][1])[case])
    assert result.returncode and "active revision unchanged" in result.stderr
    assert host.evidence() == before and not host.held()
    assert not {"stop", "up"} & set(host.log()[len(steps) :])
    # Files and image tags of the confirmed release are back as well.
    assert host.state()["images"]["worker:1"] == "new"
    assert "example.org" not in result.stderr


@pytest.mark.parametrize("step", ["stop", "up", "confirm-egress"])
def test_interrupted_run_returns_to_confirmed_pair(host, pairs, step):
    assert host.deploy(*pairs[0], release="confirmed").returncode == 0
    before = host.evidence()
    (host.docker / "queue").write_text("{}\n")
    (host.docker / ("kill-" + step)).touch()
    assert host.deploy(*pairs[1], release="next").returncode == -signal.SIGKILL
    assert host.held()
    assert host.call("prepare").returncode == 0
    assert host.evidence() == before and not host.held()
    assert host.state()["loaded"] == host.current()
    assert (host.root / "compose.yml").read_text() == "confirmed"
    assert (host.docker / "queue").read_text() == "{}\n"


def test_failed_healthcheck_restores_previous_release(host, pairs):
    assert host.deploy(*pairs[0], release="confirmed").returncode == 0
    before = host.evidence()
    (host.docker / "fail-up").write_text("1")
    result = host.deploy(*pairs[1], release="next")
    assert result.returncode and "previous release restored" in result.stderr
    assert host.evidence() == before and not host.held()
    assert (host.root / "compose.yml").read_text() == "confirmed"


def test_failed_rollback_keeps_hold_until_repair(host, pairs):
    assert host.deploy(*pairs[0]).returncode == 0
    (host.docker / "fail-up").write_text("3")
    assert "rollback failed" in host.deploy(*pairs[1]).stderr
    assert host.held()
    assert "SMTP stays held" in host.call("prepare").stderr and host.held()
    assert host.call("prepare", options=["--abandon-rollback"]).returncode == 0
    assert host.held()
    result = host.call("apply", dict(zip(("config", "policy"), pairs[1], strict=True)))
    assert result.returncode == 0 and not host.held()


def test_failed_first_installation_never_opens_traffic(host, pairs):
    (host.docker / "fail-up").write_text("1")
    result = host.deploy(*pairs[0])
    assert result.returncode and "SMTP stays held" in result.stderr
    assert host.held() and not (host.root / "policy/current").is_symlink()
    # The failed files must not be mistaken for a confirmed release.
    assert host.call("prepare").returncode == 0
    assert not (host.root / "activation/release").exists()
    assert host.deploy(*pairs[0]).returncode == 0 and not host.held()


def test_existing_stack_is_the_first_rollback_release(host, pairs):
    (host.root / "compose.yml").write_text("legacy")
    (host.root / "managed/active.yml").write_text(pairs[0][0])
    (host.root / "policy/accounts.yml").write_text(pairs[0][1])
    (host.docker / "fail-up").write_text("1")
    result = host.deploy(*pairs[1])
    assert "previous release restored" in result.stderr
    assert (host.root / "compose.yml").read_text() == "legacy"
    assert (host.root / "managed/active.yml").read_text() == pairs[0][0]
    assert host.state()["loaded"] == "legacy"
    assert host.state()["running_image"] == "old" and not host.held()
    assert host.deploy(*pairs[1]).returncode == 0
    assert len(list((host.root / "policy/revisions").iterdir())) == 2


def test_removed_profile_requires_an_empty_queue(host, config, pairs):
    changed = config.model_copy(deep=True)
    changed.profiles[0].id = changed.hosts[0].profile = changed.default_profile = "new"
    target = (dump(changed), policy_text(changed))
    assert host.deploy(*pairs[0]).returncode == 0
    before = host.evidence()
    (host.docker / "queue").write_text("{}\n")
    assert "queue is not provably empty" in host.deploy(*target).stderr
    assert host.evidence() == before and not host.held()
    (host.docker / "queue").unlink()
    assert host.deploy(*target).returncode == 0


def test_parallel_and_stale_applies_are_rejected(host, pairs):
    assert host.deploy(*pairs[0]).returncode == 0
    before = host.evidence()
    pair = dict(zip(("config", "policy"), pairs[1], strict=True))
    assert host.call("prepare", token="one").returncode == 0
    assert host.call("prepare", token="two").returncode == 0
    assert "Another deployment" in host.call("apply", pair, token="one").stderr
    with (host.root / "activation/lock").open("r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert "is running" in host.call("apply", pair, token="two").stderr
    assert host.evidence() == before
    assert host.call("apply", pair, token="two").returncode == 0


def test_standalone_seed_validates_once_and_keeps_local_files(host, pairs):
    broken = {"config": pairs[0][0], "policy": "accounts: []"}
    (host.root / "compose.yml").write_text("new")
    assert host.call("seed", broken).returncode
    files = ["policy/accounts.yml", "managed/active.yml", "data/config/draft.yml"]
    assert not any((host.root / name).exists() for name in files)
    first, second = (dict(zip(("config", "policy"), p, strict=True)) for p in pairs)
    assert json.loads(host.call("seed", first).stdout)["switched"]
    for name in files:
        with (host.root / name).open("a") as stream:
            stream.write("# local change\n")
    before = [(host.root / name).read_bytes() for name in files]
    assert not json.loads(host.call("seed", second).stdout)["switched"]
    assert [(host.root / name).read_bytes() for name in files] == before


def test_revision_is_resolved_once_and_tampering_is_rejected(host, pairs):
    assert host.deploy(*pairs[0]).returncode == 0
    reader = Revisions(host.root / "policy")
    first = reader.get()
    assert host.deploy(*pairs[1]).returncode == 0
    second = reader.get()
    assert first.id != second.id and first.config != second.config
    stored = (host.root / "policy/current").resolve()
    stored.chmod(0o750)
    (stored / "accounts.yml").chmod(0o640)
    (stored / "accounts.yml").write_text(pairs[0][1] + "# changed\n")
    with pytest.raises(ValueError, match="content mismatch"):
        Revisions(host.root / "policy").get()
    (host.root / "policy/current").unlink()
    (host.root / "policy/current").symlink_to("../elsewhere")
    with pytest.raises(ValueError, match="reference"):
        reader.get()


def test_validator_requires_both_explicit_paths(tmp_path):
    with pytest.raises(SystemExit, match="Usage"):
        validate_operator([str(tmp_path / "mailrelay.yml")])


# Pilot marker ------------------------------------------------------------------


@pytest.mark.skipif(not shutil.which("ansible-playbook"), reason="ansible-core missing")
@pytest.mark.parametrize("case", ["fresh", "marker", "unclear", "stopped"])
def test_pilot_uses_one_root_and_only_restores_its_own_stop(host, tmp_path, case):
    play = yaml.safe_load((SOURCE / "ansible/pilot-test.yml").read_text())[0]
    block = next(task for task in play["tasks"] if "block" in task)
    variables = {**play["vars"], "mailrelay_server_root": str(host.root)}
    # A deviating legacy root must not influence the marker check.
    other = tmp_path / "other/status"
    other.mkdir(parents=True)
    (other / "mail-attempted").touch()
    variables |= {"mailrelay_root": str(other.parent), "mailrelay_send_test": True}
    variables |= {"mailrelay_send_on": "localhost", "mailrelay_pilot_recipient": "a@b"}
    marker = host.root / "status/mail-attempted"
    if case == "marker":
        marker.touch()
    if case == "unclear":
        (host.docker / "fail-enqueue-reply").write_text("1")
    if case == "stopped":
        (host.docker / "state.json").write_text('{"egress": false}')
    (tmp_path / "tools").symlink_to(SOURCE / "tools")
    (tmp_path / "ansible").mkdir()
    derived = tmp_path / "ansible/pilot.yml"
    derived.write_text(
        json.dumps(
            [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "vars": variables,
                    "tasks": [block],
                }
            ]
        )
    )
    command = ["ansible-playbook", "-i", "localhost,", str(derived)]
    command += ["-e", f"ansible_python_interpreter={sys.executable}"]
    result = subprocess.run(
        command, env=host.env, capture_output=True, text=True, check=False
    )
    log = host.log() if (host.docker / "log").exists() else []
    assert (result.returncode == 0) == (case == "fresh"), result.stdout
    assert log.count("enqueue") == (1 if case in ("fresh", "unclear") else 0)
    assert log.count("start") == log.count("stop") == log.count("enqueue")
    assert marker.exists() == (case != "stopped")
