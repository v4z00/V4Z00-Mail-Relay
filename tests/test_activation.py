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
from app.revisions import Revisions, pair_id
from app.validate_operator import main as validate_operator

SOURCE = Path.cwd()
# The stand-in needs no site packages; a bare start keeps its many calls fast.
BARE_PYTHON = getattr(sys, "_base_executable", sys.executable)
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
    def __init__(self, path, docker=None):
        path.mkdir(exist_ok=True)
        self.path, self.root, self.runs = path, path / "stack", 0
        self.docker = docker or path / "docker"
        for name in ("policy", "managed", "runtime", "status", "data/config"):
            (self.root / name).mkdir(parents=True)
        self.docker.mkdir(exist_ok=True)
        binary = path / "bin"
        binary.mkdir()
        (binary / "docker").write_text(
            f'#!/bin/sh\nexec "{BARE_PYTHON}" -I -S "{SOURCE}/tests/fake_docker.py" "$@"\n'
        )
        (binary / "docker").chmod(0o755)
        self.env = {
            **os.environ,
            "PATH": f"{binary}:{os.environ['PATH']}",
            "FAKE_DOCKER": str(self.docker),
            "FAKE_SOURCE": str(SOURCE),
            "FAKE_PYTHON": sys.executable,
        }

    def copy(self, release):
        """What the role does first: a complete release in a private directory."""
        self.runs += 1
        run = self.root / f"activation/run-{self.runs}"
        for name in ("app", "docker", "tools"):
            (run / name).mkdir(parents=True)
            (run / name / "marker").write_text(release)
        names = ("compose.yml", "compose.hostdata.yml", "compose.macvlan.yml", ".env")
        for name in (*names, "Dockerfile"):
            (run / name).write_text(release)
        return run

    def command(self, run, options=(), mode="ansible", compose=COMPOSE):
        command = [sys.executable, str(SOURCE / "tools/activate_revision.py"), mode]
        command += ["--root", str(self.root), "--source", str(run), *options, "--"]
        return command + list(compose)

    def call(self, run, pair, options=(), mode="ansible", compose=COMPOSE):
        return subprocess.run(
            self.command(run, options, mode, compose),
            input=json.dumps(dict(zip(("config", "policy"), pair, strict=True))),
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )

    def deploy(self, config, policy, release="new", **options):
        return self.call(self.copy(release), (config, policy), **options)

    def releases(self):
        """Release markers of all active files and running containers."""
        names = ("compose.yml", ".env", "Dockerfile", "app/marker", "tools/marker")
        found = {(self.root / name).read_text() for name in names}
        return found | {data["release"] for data in self.containers().values()}

    def containers(self):
        return self.state()["projects"].get(str(self.root), {})

    def images(self):
        return {name: data["image"] for name, data in self.containers().items()}

    def current(self):
        return Revisions(self.root / "policy").get().id

    def state(self):
        return json.loads((self.docker / "state.json").read_text())

    def change(self, function):
        state = self.state()
        function(state)
        (self.docker / "state.json").write_text(json.dumps(state))

    def legacy(self, pair, release="legacy"):
        """A running stack from before revisions and activation state existed."""
        run = self.copy(release)
        for path in run.iterdir():
            path.rename(self.root / path.name)
        (self.root / "activation").rename(self.path / "unused")
        (self.root / "managed/active.yml").write_text(pair[0])
        (self.root / "policy/accounts.yml").write_text(pair[1])
        for action in ("build", "up"):
            subprocess.run([*COMPOSE, action], cwd=self.root, env=self.env, check=True)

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
    return Host(tmp_path / "host")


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
    # Building never moves the host-wide tag or a file of the running release.
    assert "worker:1" not in host.state()["images"]
    assert host.releases() == {"new"}
    assert "example.org" not in result.stderr


@pytest.mark.parametrize("step", ["stop", "up", "confirm-egress"])
def test_interrupted_run_returns_to_confirmed_pair(host, pairs, step):
    assert host.deploy(*pairs[0], release="confirmed").returncode == 0
    before = host.evidence()
    (host.docker / "queue").write_text("{}\n")
    (host.docker / ("kill-" + step)).touch()
    assert host.deploy(*pairs[1], release="next").returncode == -signal.SIGKILL
    assert host.held()
    # The next run first restores the confirmed release, even if it fails itself.
    assert host.deploy("hostname: [", pairs[0][1], release="broken").returncode
    assert host.evidence() == before and not host.held()
    assert host.state()["loaded"] == host.current()
    assert host.releases() == {"confirmed"}
    assert (host.docker / "queue").read_text() == "{}\n"


def test_failed_healthcheck_restores_previous_release(host, pairs):
    assert host.deploy(*pairs[0], release="confirmed").returncode == 0
    before = host.evidence()
    (host.docker / "fail-up").write_text("1")
    result = host.deploy(*pairs[1], release="next")
    assert result.returncode and "previous release restored" in result.stderr
    assert host.evidence() == before and not host.held()
    assert host.releases() == {"confirmed"}


def test_failed_rollback_keeps_hold_until_repair(host, pairs):
    assert host.deploy(*pairs[0]).returncode == 0
    (host.docker / "fail-up").write_text("3")
    assert "rollback failed" in host.deploy(*pairs[1]).stderr
    assert host.held()
    assert "SMTP stays held" in host.deploy(*pairs[1]).stderr and host.held()
    result = host.deploy(*pairs[1], options=["--abandon-rollback"])
    assert result.returncode == 0 and not host.held()


def test_failed_first_installation_never_opens_traffic(host, pairs):
    (host.docker / "fail-up").write_text("1")
    result = host.deploy(*pairs[0])
    assert result.returncode and "SMTP stays held" in result.stderr
    assert host.held() and not (host.root / "policy/current").is_symlink()
    # The failed files must not be mistaken for a confirmed release.
    (host.docker / "fail-up").write_text("1")
    assert "no previous release" in host.deploy(*pairs[0]).stderr
    assert not (host.root / "activation/release").exists()
    assert host.deploy(*pairs[0]).returncode == 0 and not host.held()


def test_existing_stack_is_the_first_rollback_release(host, pairs):
    host.legacy(pairs[0])
    before = host.images()
    # Queued mail with an unchanged account must not block the upgrade.
    (host.docker / "queue").write_text("{}\n")
    (host.docker / "fail-up").write_text("1")
    result = host.deploy(*pairs[1])
    assert "previous release restored" in result.stderr
    assert host.releases() == {"legacy"} and host.images() == before
    assert (host.root / "managed/active.yml").read_text() == pairs[0][0]
    assert host.state()["loaded"] == "legacy" and not host.held()
    assert host.deploy(*pairs[1]).returncode == 0
    assert host.releases() == {"new"}
    assert (host.docker / "queue").read_text() == "{}\n"
    assert len(list((host.root / "policy/revisions").iterdir())) == 2


def test_untracked_current_is_rejected_before_it_can_be_rolled_back(host, pairs):
    host.legacy(pairs[0])
    revision = pair_id(*pairs[0])
    policy = host.root / "policy"
    stored = policy / "revisions" / revision
    stored.mkdir(parents=True)
    for name, text in zip(("mailrelay.yml", "accounts.yml"), pairs[0], strict=True):
        (stored / name).write_text(text)
    (policy / "current").symlink_to(f"revisions/{revision}")
    before, calls = host.evidence(), host.log()
    (host.docker / "fail-up").write_text("1")

    preflight = host.call(host.root, pairs[1], options=["--check-state"], compose=())
    assert (
        preflight.returncode and "not recorded in activation state" in preflight.stderr
    )
    assert not (host.root / "activation").exists()
    result = host.deploy(*pairs[1])

    assert host.evidence() == before
    assert result.returncode and "not recorded in activation state" in result.stderr
    assert host.log() == calls and not host.held()
    assert not (host.root / "activation/state.json").exists()


@pytest.mark.parametrize(
    "conflict", ["missing", "foreign", "noncanonical", "tampered", "facts"]
)
def test_confirmed_revision_mismatch_stops_before_mutations(host, pairs, conflict):
    assert host.deploy(*pairs[0], release="confirmed").returncode == 0
    current = host.root / "policy/current"
    reference = os.readlink(current)
    journal = host.root / "activation/state.json"
    if conflict == "tampered":
        accounts = current.resolve() / "accounts.yml"
        accounts.chmod(0o640)
        accounts.write_text(pairs[0][1] + "# changed\n")
    elif conflict == "facts":
        state = json.loads(journal.read_text())
        state["facts"]["pair"] = "f" * 64
        journal.write_text(json.dumps(state))
    else:
        current.unlink()
        if conflict == "foreign":
            current.symlink_to(f"revisions/{'f' * 64}")
        elif conflict == "noncanonical":
            current.symlink_to(f"../foreign/{reference.split('/')[-1]}")
    before, calls = journal.read_bytes(), host.log()

    result = host.deploy(*pairs[1], options=["--abandon-rollback"])

    assert result.returncode and "confirmed revision" in result.stderr
    assert journal.read_bytes() == before and not host.held()
    assert host.log() == calls and host.releases() == {"confirmed"}


def test_interrupted_first_legacy_switch_can_be_resumed(host, pairs):
    host.legacy(pairs[0])
    assert host.call(host.root, pairs[0], options=["--check-state"]).returncode == 0
    assert not (host.root / "activation").exists()
    (host.docker / "kill-up").write_text("1")
    assert host.deploy(*pairs[1]).returncode == -signal.SIGKILL
    assert host.current() == pair_id(*pairs[1]) and host.held()
    assert host.call(host.root, pairs[1], options=["--check-state"]).returncode == 0

    assert host.deploy(*pairs[1], release="resumed").returncode == 0
    assert host.releases() == {"resumed"} and not host.held()


@pytest.mark.parametrize("legacy", [False, True])
def test_rollback_uses_running_image_ids_and_spares_the_neighbour(
    host, tmp_path, pairs, legacy
):
    if legacy:
        host.legacy(pairs[0])
    else:
        assert host.deploy(*pairs[0], release="first").returncode == 0
    neighbour = Host(tmp_path / "neighbour", host.docker)
    neighbour.legacy(pairs[0], release="other")
    tags = {k: v for k, v in host.state()["images"].items() if ":stack" not in k}
    before, other = host.images(), neighbour.images()
    assert before != other and set(tags.values()) == set(other.values())
    (host.docker / "fail-up").write_text("1")
    assert "restored" in host.deploy(*pairs[1], release="second").stderr
    assert host.images() == before and neighbour.images() == other
    assert host.deploy(*pairs[1], release="third").returncode == 0
    assert neighbour.images() == other
    now = {k: v for k, v in host.state()["images"].items() if ":stack" not in k}
    assert now == tags


def test_unclear_running_image_stops_before_the_switch(host, pairs):
    host.legacy(pairs[0])
    host.change(lambda state: state["projects"][str(host.root)].pop("queue"))
    result = host.deploy(*pairs[1])
    assert "service queue is not clear" in result.stderr
    assert not host.held() and host.releases() == {"legacy"}
    assert host.deploy(*pairs[1], options=["--abandon-rollback"]).returncode == 0


def test_old_image_tags_of_this_stack_are_removed(host, pairs):
    for number in range(4):
        assert host.deploy(*pairs[number % 2], release=str(number)).returncode == 0
    tags = [name for name in host.state()["images"] if ":stack" in name]
    # Two images each for the active and the previous release.
    assert len(tags) == 4 and len(host.state()["images"]) == 4


def test_rollback_removes_a_newly_added_vip_holder(host, pairs):
    assert host.deploy(*pairs[0]).returncode == 0
    (host.docker / "fail-up").write_text("1")
    overlay = [*COMPOSE, "-f", "compose.macvlan.yml"]
    assert "restored" in host.deploy(*pairs[1], compose=overlay).stderr
    assert "keepalived" not in host.containers()


def changed_route(config, case):
    changed, policy = config.model_copy(deep=True), {}
    profile = changed.profiles[0]
    if case == "profile":
        profile.id = changed.hosts[0].profile = changed.default_profile = "new"
    elif case == "server":
        profile.server = "other.example.org"
    elif case == "login":
        profile.username, profile.secret_file = "other", "/run/secrets/other"
    elif case == "sender":
        policy = {"senders": ["host@example.org"]}
    elif case == "recipient":
        policy = {"recipients": ["only@example.org"]}
    return dump(changed), policy_text(changed, **policy)


@pytest.mark.parametrize("case", ["profile", "server", "login", "sender", "recipient"])
@pytest.mark.parametrize("legacy", [False, True])
def test_changed_delivery_requires_an_empty_queue(host, config, pairs, case, legacy):
    target = changed_route(config, case)
    if legacy:
        host.legacy(pairs[0])
    else:
        assert host.deploy(*pairs[0]).returncode == 0
    before = host.containers()
    (host.docker / "queue").write_text("{}\n")
    result = host.deploy(*target)
    assert "queue is not provably empty" in result.stderr
    assert "example.org" not in result.stderr
    assert host.containers() == before and not host.held()
    (host.docker / "queue").unlink()
    assert host.deploy(*target).returncode == 0


def test_wider_permissions_keep_the_queue(host, config, pairs):
    (host.docker / "queue").write_text("{}\n")
    narrow = policy_text(config, recipients=["a@example.org"])
    assert host.deploy(dump(config), narrow).returncode == 0
    wider = policy_text(config, recipients=["a@example.org", "b@example.org"])
    assert host.deploy(dump(config), wider).returncode == 0
    rotated = config.model_copy(deep=True)
    rotated.profiles[0].name = "Renamed"
    assert host.deploy(dump(rotated), policy_text(rotated)).returncode == 0


def test_interleaved_runs_activate_exactly_one_release(host, pairs):
    assert host.deploy(*pairs[0], release="base").returncode == 0
    first, second = host.copy("A"), host.copy("B")
    # A finishes copying only after B has started; both remain complete.
    (first / "compose.yml").write_text("A")
    assert host.call(second, pairs[1]).returncode == 0
    assert host.releases() == {"B"}
    assert host.call(first, pairs[0]).returncode == 0
    assert host.releases() == {"A"}


def test_run_during_a_build_is_rejected_without_changes(host, pairs):
    assert host.deploy(*pairs[0], release="base").returncode == 0
    before = host.evidence()
    with (host.root / "activation/lock").open("r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert "is running" in host.deploy(*pairs[1], release="B").stderr
    assert host.evidence() == before and host.releases() == {"base"}


@pytest.mark.parametrize("mode", ["ansible", "standalone"])
def test_parallel_processes_never_mix_releases(host, pairs, mode):
    assert host.deploy(*pairs[0], release="base", mode=mode).returncode == 0
    processes = []
    for index, release in enumerate("ABCD"):
        command = host.command(host.copy(release), mode=mode)
        process = subprocess.Popen(
            command, env=host.env, stdin=subprocess.PIPE, stderr=subprocess.PIPE
        )
        pair = dict(zip(("config", "policy"), pairs[index % 2], strict=True))
        process.stdin.write(json.dumps(pair).encode())
        process.stdin.close()
        processes.append(process)
    errors = [process.stderr.read() for process in processes]
    codes = [process.wait() for process in processes]
    assert 0 in codes
    assert all(b"is running" in e for e, c in zip(errors, codes, strict=True) if c)
    releases = host.releases()
    if mode == "standalone":
        assert (host.root / ".env").read_text() == "base"
        releases.discard("base")
    assert len(releases) == 1 and not host.held()


def test_standalone_seed_validates_once_and_keeps_local_files(host, pairs):
    broken = host.deploy(pairs[0][0], "accounts: []", mode="standalone")
    assert broken.returncode
    files = ["policy/accounts.yml", "managed/active.yml", "data/config/draft.yml"]
    assert not any((host.root / name).exists() for name in files)
    assert not (host.root / "compose.yml").exists()
    assert host.deploy(*pairs[0], mode="standalone").returncode == 0
    for name in (*files, ".env"):
        with (host.root / name).open("a") as stream:
            stream.write("# local change\n")
    before = [(host.root / name).read_bytes() for name in (*files, ".env")]
    images = host.images()
    (host.docker / "fail-up").write_text("1")
    failed = host.deploy(*pairs[1], release="next", mode="standalone")
    assert "previous release restored" in failed.stderr and host.images() == images
    assert host.deploy(*pairs[1], release="next", mode="standalone").returncode == 0
    assert [(host.root / name).read_bytes() for name in (*files, ".env")] == before
    assert not host.held()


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


PILOT_CASES = {
    # case: (succeeds, enqueued, egress started)
    "fresh": (True, 1, 1),
    "marker": (False, 0, 0),
    "unclear": (False, 1, 1),
    "stopped": (False, 0, 0),
    "stop-failed": (False, 0, 0),
    "ps-failed": (False, 0, 0),
    "status-lost": (False, 1, 0),
    "inspect-failed": (False, 0, 0),
    "replaced": (False, 0, 0),
}


@pytest.mark.skipif(not shutil.which("ansible-playbook"), reason="ansible-core missing")
@pytest.mark.parametrize("legacy_root", [False, True])
@pytest.mark.parametrize("case", PILOT_CASES)
def test_pilot_uses_one_root_and_only_restores_its_own_stop(
    host, tmp_path, pairs, case, legacy_root
):
    host.legacy(pairs[0])
    (host.docker / "log").unlink()
    playbook = Path(os.environ.get("PILOT_PLAYBOOK", SOURCE / "ansible/pilot-test.yml"))
    play = yaml.safe_load(playbook.read_text())[0]
    block = next(task for task in play["tasks"] if "block" in task)
    variables = {**play["vars"], "mailrelay_server_root": str(host.root)}
    if legacy_root:
        # A deviating legacy root must not influence the marker check.
        other = tmp_path / "other/status"
        other.mkdir(parents=True)
        (other / "mail-attempted").touch()
        variables["mailrelay_root"] = str(other.parent)
    variables |= {"mailrelay_send_test": True, "mailrelay_send_on": "localhost"}
    variables["mailrelay_pilot_recipient"] = "a@b"
    marker = host.root / "status/mail-attempted"
    files = {
        "unclear": ("fail-enqueue-reply", "1"),
        "stop-failed": ("fail-stop", "1"),
        "ps-failed": ("fail-ps", "after:1"),
        "status-lost": ("fail-ps", "after:2"),
        "inspect-failed": ("fail-inspect", "1"),
        "replaced": ("replace-egress", ""),
    }
    if case in files:
        (host.docker / files[case][0]).write_text(files[case][1])
    if case == "marker":
        marker.touch()
    if case == "stopped":
        project = str(host.root)
        host.change(
            lambda state: state["projects"][project]["egress"].update(state="exited")
        )
    (tmp_path / "tools").symlink_to(SOURCE / "tools")
    (tmp_path / "ansible").mkdir()
    derived = tmp_path / "ansible/pilot.yml"
    data = {"hosts": "localhost", "connection": "local", "gather_facts": False}
    derived.write_text(json.dumps([{**data, "vars": variables, "tasks": [block]}]))
    command = ["ansible-playbook", "-i", "localhost,", str(derived)]
    command += ["-e", f"ansible_python_interpreter={sys.executable}"]
    result = subprocess.run(
        command, env=host.env, capture_output=True, text=True, check=False
    )
    log = host.log() if (host.docker / "log").exists() else []
    succeeds, enqueued, started = PILOT_CASES[case]
    assert (result.returncode == 0) == succeeds, result.stdout
    assert (log.count("enqueue"), log.count("start")) == (enqueued, started)
    assert marker.exists() == (case == "marker" or enqueued == 1)
    if case in (
        "stop-failed",
        "ps-failed",
        "status-lost",
        "inspect-failed",
        "replaced",
    ):
        assert "Egress state is unclear" in result.stdout
