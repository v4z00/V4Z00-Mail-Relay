#!/usr/bin/env python3
"""Activate one policy/configuration pair on a Docker host (stdlib only, root).

Called by the Ansible role, never by the web UI. A lock serialises activations
per stack. State is durable: an interrupted run keeps SMTP traffic on hold until
the next run has returned to the last confirmed revision.

prepare  Recover an interrupted run and save the release files and image IDs.
apply    Read the pair as JSON on stdin, validate, switch, confirm, release.
seed     Standalone only: install the first pair, keep every existing file.
"""

import argparse
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

RELEASE_FILES = (
    "compose.yml",
    "compose.hostdata.yml",
    "compose.macvlan.yml",
    ".env",
    "keepalived.conf",
)
CONSUMERS = ("broker", "relay", "egress")
CONFIG_NAME = "mailrelay.yml"
POLICY_NAME = "accounts.yml"


class Failure(Exception):
    """Safe message for the operator; never contains configuration values."""


def sha256(text):
    return hashlib.sha256(text.encode()).hexdigest()


def pair_id(config, policy):
    return sha256(sha256(config) + "\n" + sha256(policy))


def sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def own(path, uid, gid):
    if os.geteuid() == 0:
        os.chown(path, uid, gid)


def atomic(path, data, mode, uid=0, gid=0):
    path = Path(path)
    descriptor, name = tempfile.mkstemp(dir=path.parent, prefix=".pending-")
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            own(name, uid, gid)
            os.fsync(stream.fileno())
        os.replace(name, path)
        sync_directory(path.parent)
    finally:
        if os.path.exists(name):
            os.unlink(name)


class Stack:
    def __init__(self, root, compose, attempts=30, delay=2):
        self.root, self.compose = Path(root), list(compose)
        self.attempts, self.delay = attempts, delay
        self.private = self.root / "activation"
        self.policy = self.root / "policy"
        self.link = self.policy / "current"
        self.hold = self.root / "runtime" / "hold"
        self.snapshot = self.private / "release"

    @contextlib.contextmanager
    def lock(self):
        self.private.mkdir(mode=0o700, exist_ok=True)
        descriptor = os.open(
            self.private / "lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600
        )
        with os.fdopen(descriptor, "r+") as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Failure("Another activation of this stack is running") from None
            yield

    # Durable state -----------------------------------------------------------
    def state(self):
        path = self.private / "state.json"
        if not path.exists():
            return {"phase": "new", "confirmed": None}
        return json.loads(path.read_text())

    def save(self, state, **changes):
        state.update(changes)
        data = json.dumps(state, sort_keys=True, indent=2) + "\n"
        atomic(self.private / "state.json", data.encode(), 0o600)

    def current(self):
        return os.readlink(self.link).split("/")[-1] if self.link.is_symlink() else None

    def point(self, revision):
        if revision is None:
            self.link.unlink(missing_ok=True)
        elif self.current() != revision:
            pending = self.policy / ".current-pending"
            pending.unlink(missing_ok=True)
            pending.symlink_to("revisions/" + revision)
            os.replace(pending, self.link)
        sync_directory(self.policy)

    def stop_traffic(self):
        atomic(self.hold, b"activation\n", 0o644)

    def release_traffic(self):
        if self.hold.exists():
            self.hold.unlink()
            sync_directory(self.hold.parent)

    # Docker --------------------------------------------------------------------
    def run(self, command, message, check=True):
        result = subprocess.run(
            command, cwd=self.root, capture_output=True, text=True, check=False
        )
        # Captured output may name accounts or hosts and is deliberately dropped.
        if check and result.returncode:
            raise Failure(message)
        return result

    def compose_run(self, *arguments, message="Compose command failed", check=True):
        return self.run([*self.compose, *arguments], message, check)

    def images(self):
        output = self.compose_run("config", "--images", message="Invalid Compose files")
        return sorted(set(output.stdout.split()))

    def worker_image(self):
        output = self.compose_run(
            "config", "--format", "json", message="Invalid Compose files"
        )
        return json.loads(output.stdout)["services"]["broker"]["image"]

    def validate(self, revision, image):
        directory = self.policy / "revisions" / revision
        result = self.run(
            ["docker", "run", "--rm", "--pull", "never", "--network", "none"]
            + ["--read-only", "--cap-drop", "ALL", "--user", "11002:11010"]
            + ["--security-opt", "no-new-privileges:true"]
            + ["--mount", f"type=bind,src={directory},dst=/candidate,readonly"]
            + [image, "python", "-m", "app.validate_operator"]
            + ["/candidate/" + CONFIG_NAME, "/candidate/" + POLICY_NAME],
            "Configuration/policy pair rejected; active revision unchanged",
        )
        facts = json.loads(result.stdout)
        if facts["pair"] != revision:
            raise Failure("Validator checked a different pair")
        return facts

    # Release files and images ------------------------------------------------
    def save_release(self, confirmed):
        """Keep the confirmed release until a newer one has been confirmed."""
        saved = self.snapshot / "release.json"
        if saved.exists() and json.loads(saved.read_text())["revision"] == confirmed:
            return
        shutil.rmtree(self.snapshot, ignore_errors=True)
        self.snapshot.mkdir(mode=0o700)
        compose = self.state().get("compose") or self.existing_compose()
        previous = Stack(self.root, compose)
        images = {}
        for name in previous.images():
            found = self.run(
                ["docker", "image", "inspect", "--format", "{{.Id}}", name],
                "Cannot inspect image",
                check=False,
            )
            if found.returncode == 0:
                images[name] = found.stdout.strip()
                # A tag protects the previous image from an image prune.
                self.run(
                    ["docker", "image", "tag", images[name]]
                    + [name.rsplit(":", 1)[0] + ":rollback"],
                    "Cannot keep the previous image",
                )
        files = [name for name in RELEASE_FILES if (self.root / name).is_file()]
        for name in files:
            atomic(self.snapshot / name, (self.root / name).read_bytes(), 0o600)
        data = {"compose": compose, "images": images, "files": files}
        data["revision"] = confirmed
        atomic(saved, json.dumps(data).encode(), 0o600)

    def existing_compose(self):
        """Compose files of a stack deployed before activation state existed."""
        command = list(self.compose)
        environment = self.root / ".env"
        ha = environment.is_file() and any(
            line.startswith("RELAY_MACVLAN_NETWORK=")
            for line in environment.read_text().splitlines()
        )
        overlay = ["-f", "compose.macvlan.yml"]
        present = "compose.macvlan.yml" in command
        if ha and not present:
            index = command.index("compose.hostdata.yml") + 1
            command[index:index] = overlay
        elif present and not ha:
            index = command.index("compose.macvlan.yml")
            del command[index - 1 : index + 1]
        return command

    def restore_release(self):
        path = self.snapshot / "release.json"
        if not path.exists():
            return None
        data = json.loads(path.read_text())
        for name in data["files"]:
            mode = 0o600 if name == ".env" else 0o644
            atomic(self.root / name, (self.snapshot / name).read_bytes(), mode)
        for name, image in data["images"].items():
            self.run(
                ["docker", "image", "tag", image, name],
                "Cannot restore the previous image",
            )
        return Stack(self.root, data["compose"], self.attempts, self.delay)

    # Activation --------------------------------------------------------------
    def stage(self, config, policy):
        """Store one immutable pair; an existing directory must match exactly."""
        revision = pair_id(config, policy)
        parent = self.policy / "revisions"
        parent.mkdir(mode=0o750, exist_ok=True)
        own(parent, 0, 11010)
        parent.chmod(0o750)
        target = parent / revision
        if target.exists():
            names = (CONFIG_NAME, POLICY_NAME)
            if pair_id(*((target / name).read_text() for name in names)) != revision:
                raise Failure("Stored revision was modified")
            return revision
        pending = Path(tempfile.mkdtemp(dir=parent, prefix=".pending-"))
        try:
            for name, text in ((CONFIG_NAME, config), (POLICY_NAME, policy)):
                atomic(pending / name, text.encode(), 0o440, 0, 11010)
            own(pending, 0, 11010)
            pending.chmod(0o550)
            os.replace(pending, target)
            sync_directory(parent)
        finally:
            shutil.rmtree(pending, ignore_errors=True)
        return revision

    def start(self):
        self.compose_run(
            *("up", "-d", "--no-build", "--force-recreate"),
            *("--wait", "--wait-timeout", "180"),
            message="Containers did not become healthy",
        )

    def confirm(self, facts):
        for service in CONSUMERS:
            expected = facts["runtime" if service == "relay" else "pair"]
            for attempt in range(self.attempts):
                result = self.compose_run(
                    *("exec", "-T", service, "python", "-m", "app.revisions"),
                    *(service, expected),
                    check=False,
                )
                if result.returncode == 0:
                    break
                if attempt + 1 < self.attempts:
                    time.sleep(self.delay)
            else:
                raise Failure(f"Service {service} did not confirm the revision")

    def rollback(self, state):
        """Return to the last confirmed release, then open traffic again."""
        self.stop_traffic()
        attempted = Stack(self.root, state["attempted"])
        overlay = "compose.macvlan.yml"
        saved = self.snapshot / "release.json"
        if overlay in attempted.compose and not (
            saved.exists() and overlay in json.loads(saved.read_text())["compose"]
        ):
            # The previous release cannot manage the newly added VIP holder.
            attempted.compose_run("rm", "-s", "-f", "keepalived", check=False)
        previous = self.restore_release()
        self.point(state["confirmed"])
        if previous is None:
            attempted.compose_run("stop", "relay", "egress", check=False)
            self.save(state, phase="failed")
            return False
        previous.start()
        if state.get("facts"):
            previous.confirm(state["facts"])
        # Without confirmed facts the previous release predates revisions. It
        # reads managed/active.yml and policy/accounts.yml, which are untouched.
        self.save(state, phase="confirmed" if state["confirmed"] else "legacy")
        self.release_traffic()
        return True

    def recover(self, state):
        if state["phase"] == "switching":
            try:
                self.rollback(state)
            except Failure as error:
                raise Failure(f"{error} during recovery; SMTP stays held") from error
        elif state["phase"] in ("confirmed", "legacy"):
            self.release_traffic()

    def require_routes(self, state, facts):
        """Queued mail of a removed profile could never be delivered."""
        previous = state.get("profiles")
        if previous is not None and set(previous) <= set(facts["profiles"]):
            return
        result = self.compose_run("exec", "-T", "queue", "postqueue", "-j", check=False)
        if result.returncode or result.stdout.strip():
            raise Failure("Profiles were removed, but the queue is not provably empty")

    def apply(self, config, policy, token, build=True):
        state = self.state()
        if state.get("token") != token:
            raise Failure("Another deployment prepared this stack; start again")
        if state["phase"] == "switching":
            self.recover(state)
            raise Failure("Interrupted activation was rolled back; start again")
        # One preparation covers one attempt.
        self.save(state, token=None)
        try:
            self.compose_run("config", "--quiet", message="Invalid Compose files")
            if build:
                self.compose_run("build", message="Image build failed")
            image = self.worker_image()
            revision = self.stage(config, policy)
            facts = self.validate(revision, image)
            existing = (self.snapshot / "release.json").exists()
            if existing and not state["confirmed"]:
                self.adopt(state, image)
            if existing:
                self.require_routes(state, facts)
        except Failure:
            self.restore_release()
            raise
        switched = self.current() != revision
        self.save(state, phase="switching", target=revision, attempted=self.compose)
        try:
            self.stop_traffic()
            self.compose_run("stop", "relay", "egress", message="Cannot pause SMTP")
            if existing:
                self.require_routes(state, facts)
            self.point(revision)
            self.start()
            self.confirm(facts)
        except Failure as error:
            try:
                restored = self.rollback(state)
            except Failure as second:
                raise Failure(
                    f"{error}; rollback failed ({second}), SMTP stays held"
                ) from error
            if restored:
                raise Failure(f"{error}; previous release restored") from error
            raise Failure(f"{error}; no previous release, SMTP stays held") from error
        self.save(
            state,
            phase="confirmed",
            confirmed=revision,
            facts=facts,
            profiles=facts["profiles"],
            compose=self.compose,
        )
        shutil.rmtree(self.snapshot, ignore_errors=True)
        self.release_traffic()
        # Copies for the read-only UI and a manual downgrade. No worker reads them.
        atomic(self.root / "managed/active.yml", config.encode(), 0o640, 0, 11010)
        atomic(self.policy / POLICY_NAME, policy.encode(), 0o640, 0, 11010)
        return {"revision": revision, "switched": switched}

    def adopt(self, state, image):
        """Store the pair of a pre-revision stack as evidence and route baseline."""
        names = (self.root / "managed/active.yml", self.policy / POLICY_NAME)
        if not all(path.is_file() for path in names):
            return
        revision = self.stage(*(path.read_text() for path in names))
        self.save(state, adopted=revision)
        with contextlib.suppress(Failure):
            self.save(state, profiles=self.validate(revision, image)["profiles"])

    def prepare(self, token, abandon=False):
        state = self.state()
        # Fixed on the first run: an unconfirmed first installation must never
        # become the release that a later failure returns to.
        state.setdefault("existing", (self.root / "compose.yml").exists())
        if abandon and state["phase"] == "switching":
            # Operator decision: repair forward, traffic stays held until confirmed.
            self.save(state, phase="failed")
        self.recover(state)
        if state["confirmed"] or state["existing"]:
            self.save_release(state["confirmed"])
        self.save(state, token=token)
        return {"revision": self.current(), "switched": False}

    def seed(self, config, policy):
        """First standalone start. The UI and provisioner own everything later."""
        active, accounts = self.root / "managed/active.yml", self.policy / POLICY_NAME
        runtime = self.root / "runtime/active.yml"
        if accounts.exists() and (active.exists() or runtime.exists()):
            return {"revision": None, "switched": False}
        self.compose_run("config", "--quiet", message="Invalid Compose files")
        self.compose_run("build", message="Image build failed")
        if accounts.exists():
            policy = accounts.read_text()
        with tempfile.TemporaryDirectory(dir=self.private) as temporary:
            candidate = Stack(self.root, self.compose)
            candidate.policy = Path(temporary)
            candidate.validate(candidate.stage(config, policy), self.worker_image())
        atomic(active, config.encode(), 0o640, 0, 11010)
        draft = self.root / "data/config/draft.yml"
        if not draft.exists():
            atomic(draft, config.encode(), 0o640, 11001, 11011)
        if not accounts.exists():
            atomic(accounts, policy.encode(), 0o640, 0, 11010)
        return {"revision": None, "switched": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "apply", "seed"))
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--token", default="")
    parser.add_argument("--abandon-rollback", action="store_true")
    parser.add_argument("compose", nargs="+", help="Compose command after --")
    arguments = parser.parse_args()
    stack = Stack(arguments.root, arguments.compose)
    os.umask(0o027)
    try:
        with stack.lock():
            if arguments.action == "prepare":
                result = stack.prepare(arguments.token, arguments.abandon_rollback)
            else:
                pair = json.load(sys.stdin)
                if arguments.action == "seed":
                    result = stack.seed(pair["config"], pair["policy"])
                else:
                    result = stack.apply(
                        pair["config"], pair["policy"], arguments.token
                    )
    except Failure as error:
        raise SystemExit(f"Activation stopped: {error}") from None
    print(json.dumps(result))


if __name__ == "__main__":
    main()
