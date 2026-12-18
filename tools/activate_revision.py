#!/usr/bin/env python3
"""Deploy one complete release on a Docker host (stdlib only, root).

Called by the Ansible role, never by the web UI. The role copies every release
into its own run directory. One lock covers build, validation, switch and
confirmation, so concurrent runs cannot mix files, images or revisions. State is
durable: an interrupted run keeps SMTP traffic on hold until the next run has
returned to the last confirmed release.

ansible     Read the pair as JSON on stdin, validate, switch, confirm, release.
standalone  Install the first pair only; keep every existing policy and draft.
"""

import argparse
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time

PINS = "compose.images.yml"
RELEASE_ITEMS = (
    "app",
    "docker",
    "tools",
    "Dockerfile",
    "Dockerfile.dockerignore",
    "requirements.txt",
    "compose.yml",
    "compose.hostdata.yml",
    "compose.macvlan.yml",
    ".env",
    "keepalived.conf",
    PINS,
)
OVERLAY = "compose.macvlan.yml"
REQUIRED = ("broker", "relay", "queue", "egress")
CONSUMERS = ("broker", "relay", "egress")
CONFIG_NAME = "mailrelay.yml"
POLICY_NAME = "accounts.yml"
REVISION_ID = re.compile(r"[0-9a-f]{64}")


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


def remove(path):
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def copy_item(source, target):
    if source.is_dir():
        shutil.copytree(source, target, symlinks=True)
    else:
        shutil.copy2(source, target, follow_symlinks=False)


def sync_tree(path):
    for directory, _, files in os.walk(path, topdown=False):
        for name in files:
            file = Path(directory) / name
            if not file.is_symlink():
                with file.open("rb") as stream:
                    os.fsync(stream.fileno())
        sync_directory(directory)


def repository(image):
    head, separator, tail = image.partition("@")[0].rpartition(":")
    return head if separator and "/" not in tail else image


class Stack:
    def __init__(self, root, compose, directory=None, attempts=30, delay=2):
        self.root, self.compose = Path(root), list(compose)
        self.directory = Path(directory or root)
        self.attempts, self.delay = attempts, delay
        self.private = self.root / "activation"
        self.policy = self.root / "policy"
        self.link = self.policy / "current"
        self.hold = self.root / "runtime" / "hold"
        self.snapshot = self.private / "release"
        self.previous = self.private / "previous"
        # Image tags are host-wide. This prefix belongs to one stack directory.
        self.tag = "stack" + sha256(str(self.root))[:12] + "-"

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
        try:
            if not stat.S_ISREG(path.lstat().st_mode):
                raise Failure("Activation state must be a regular file")
            return json.loads(path.read_text())
        except FileNotFoundError:
            return {"phase": "new", "confirmed": None}
        except (OSError, ValueError):
            raise Failure("Cannot read activation state") from None

    def check_state(self, state):
        if not isinstance(state, dict) or not {"phase", "confirmed"} <= state.keys():
            raise Failure("Invalid activation state")
        phase, confirmed = state["phase"], state["confirmed"]
        if phase not in ("new", "legacy", "confirmed", "switching", "failed"):
            raise Failure("Invalid activation state")
        if confirmed is not None:
            if phase in ("new", "legacy") or not (
                isinstance(confirmed, str) and REVISION_ID.fullmatch(confirmed)
            ):
                raise Failure("Invalid confirmed revision in activation state")
            facts = state.get("facts")
            if not isinstance(facts, dict) or facts.get("pair") != confirmed:
                raise Failure("Confirmation facts disagree with the confirmed revision")
        elif phase == "confirmed":
            raise Failure("Missing confirmed revision in activation state")

        expected = {f"revisions/{confirmed}" if confirmed else None}
        # A recorded switch can be interrupted on either side of point().
        # An explicitly abandoned rollback may also leave that target held.
        if phase == "switching" or (phase == "failed" and self.hold.is_file()):
            target = state.get("target")
            if not {"mode", "attempted", "services", "target"} <= state.keys() or (
                target is not None
                and not (isinstance(target, str) and REVISION_ID.fullmatch(target))
            ):
                raise Failure("Invalid target revision in activation state")
            expected.add(f"revisions/{target}" if target else None)

        try:
            reference = os.readlink(self.link)
        except FileNotFoundError:
            reference = None
        except OSError:
            raise Failure(
                "Cannot read policy/current as a confirmed revision"
            ) from None
        if reference not in expected:
            if confirmed is None:
                raise Failure("policy/current is not recorded in activation state")
            raise Failure("policy/current disagrees with the confirmed revision")
        if confirmed:
            directory = self.policy / "revisions" / confirmed
            config, policy = directory / CONFIG_NAME, directory / POLICY_NAME
            if any(
                path.is_symlink()
                for path in (directory.parent, directory, config, policy)
            ) or not (config.is_file() and policy.is_file()):
                raise Failure("Invalid files for the confirmed revision")
            try:
                actual = pair_id(config.read_text(), policy.read_text())
            except (OSError, ValueError):
                raise Failure("Cannot read the confirmed revision") from None
            if actual != confirmed:
                raise Failure("Files do not match the confirmed revision")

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
            command, cwd=self.directory, capture_output=True, text=True, check=False
        )
        # Captured output may name accounts or hosts and is deliberately dropped.
        if check and result.returncode:
            raise Failure(message)
        return result

    def compose_run(self, *arguments, message="Compose command failed", check=True):
        return self.run([*self.compose, *arguments], message, check)

    def pinned(self):
        """Compose command that uses the image IDs recorded for this release."""
        return Stack(self.root, [*self.compose, "-f", PINS], self.directory)

    def services(self):
        output = self.compose_run(
            "config", "--format", "json", message="Invalid Compose files"
        )
        services = json.loads(output.stdout)["services"]
        return {name: data["image"] for name, data in services.items()}

    def image_id(self, image):
        result = self.run(
            ["docker", "image", "inspect", "--format", "{{.Id}}", image],
            "Image is missing",
        )
        return result.stdout.strip()

    def container_images(self, service):
        """Image IDs of the actual containers, not of a movable tag."""
        listed = self.compose_run("ps", "--all", "-q", service, check=False)
        found = set()
        for container in listed.stdout.split() if listed.returncode == 0 else []:
            result = self.run(
                ["docker", "container", "inspect", "--format", "{{.Image}}", container],
                "Cannot inspect a running container",
            )
            found.add(result.stdout.strip())
        return found

    def pin(self, images, names, directory):
        """Give each image a content-bound tag of this stack and select it."""
        tags = {}
        for service, identifier in images.items():
            name = repository(names[service])
            tags[service] = f"{name}:{self.tag}{identifier.rpartition(':')[2]}"
            self.run(
                ["docker", "image", "tag", identifier, tags[service]],
                "Cannot keep an image of this stack",
            )
        data = {"services": {name: {"image": tag} for name, tag in tags.items()}}
        atomic(Path(directory) / PINS, json.dumps(data, indent=2).encode(), 0o644)

    def build(self):
        """Build below a tag unique to this run; shared tags stay untouched."""
        self.compose_run("config", "--quiet", message="Invalid Compose files")
        names = self.services()
        suffix = ":build-" + sha256(str(self.directory))[:24]
        builds = {service: repository(name) + suffix for service, name in names.items()}
        data = {"services": {name: {"image": tag} for name, tag in builds.items()}}
        atomic(self.directory / "compose.build.yml", json.dumps(data).encode(), 0o644)
        try:
            self.compose_run(
                *("-f", "compose.build.yml", "build"), message="Image build failed"
            )
            images = {service: self.image_id(tag) for service, tag in builds.items()}
            self.pin(images, names, self.directory)
        finally:
            for tag in sorted(set(builds.values())):
                self.run(["docker", "image", "rm", tag], "", check=False)
        return images

    def discard_tags(self):
        """Drop tags of this stack that neither kept release refers to."""
        kept = set()
        for directory in (self.root, self.snapshot, self.previous):
            path = directory / PINS
            if path.is_file():
                services = json.loads(path.read_text())["services"]
                kept |= {data["image"] for data in services.values()}
        listed = self.run(
            ["docker", "image", "ls", "--format", "{{.Repository}}:{{.Tag}}"],
            "",
            check=False,
        )
        for tag in set(listed.stdout.split()) - kept:
            if tag.rpartition(":")[2].startswith(self.tag):
                self.run(["docker", "image", "rm", tag], "", check=False)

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
    def capture(self, state):
        """Save files and the image IDs of the containers that really run."""
        previous = Stack(self.root, state.get("compose") or self.existing_compose())
        if (self.root / PINS).is_file():
            previous = previous.pinned()
        names, images = previous.services(), {}
        for service in names:
            found = previous.container_images(service)
            if len(found) == 1:
                images[service] = found.pop()
            elif found or service in REQUIRED:
                raise Failure(
                    f"Image of running service {service} is not clear; SMTP unchanged"
                )
        pending = self.private / ".release-pending"
        remove(pending)
        pending.mkdir(mode=0o700)
        for name in RELEASE_ITEMS:
            if (self.root / name).exists():
                copy_item(self.root / name, pending / name)
        self.pin(images, names, pending)
        base = previous.compose
        if base[-2:] == ["-f", PINS]:
            base = base[:-2]
        data = {"compose": base, "images": images, "revision": state["confirmed"]}
        atomic(pending / "release.json", json.dumps(data).encode(), 0o600)
        sync_tree(pending)
        remove(self.snapshot)
        os.replace(pending, self.snapshot)
        sync_directory(self.private)

    def saved_release(self):
        path = self.snapshot / "release.json"
        if not path.exists():
            return None
        data = json.loads(path.read_text())
        if (
            not {"compose", "images"} <= data.keys()
            or not (self.snapshot / PINS).is_file()
        ):
            raise Failure("Saved release has an unsupported format")
        return data

    def install(self, source):
        """Make the stack directory equal to exactly one release."""
        for name in RELEASE_ITEMS:
            target, incoming = self.root / name, self.private / (".new-" + name)
            remove(incoming)
            if (source / name).exists():
                copy_item(source / name, incoming)
            if target.is_dir():
                replaced = self.private / (".old-" + name)
                remove(replaced)
                os.replace(target, replaced)
                remove(replaced)
            if incoming.exists():
                os.replace(incoming, target)
            else:
                remove(target)
        for name in RELEASE_ITEMS:
            path = self.root / name
            if path.is_dir():
                sync_tree(path)
            elif path.is_file() and not path.is_symlink():
                with path.open("rb") as stream:
                    os.fsync(stream.fileno())
        sync_directory(self.root)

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

    def start(self, images):
        """Start exactly these services and prove which images they run."""
        stack = self.pinned()
        stack.compose_run(
            *("up", "-d", "--no-build", "--force-recreate"),
            *("--wait", "--wait-timeout", "180", *sorted(images)),
            message="Containers did not become healthy",
        )
        for service, identifier in images.items():
            if stack.container_images(service) != {identifier}:
                raise Failure(f"Service {service} runs an unexpected image")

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
        saved = self.saved_release()
        attempted = Stack(self.root, state["attempted"])
        if saved is None:
            attempted.compose_run("stop", "relay", "egress", check=False)
            if state["mode"] == "ansible":
                self.point(state["confirmed"])
            self.save(state, phase="failed")
            return False
        # The previous release cannot manage services added by this attempt, for
        # example a new VIP holder.
        added = sorted(set(state["services"]) - set(saved["images"]))
        if added:
            attempted.compose_run("rm", "-s", "-f", *added, check=False)
        self.install(self.snapshot)
        if state["mode"] == "ansible":
            self.point(state["confirmed"])
        previous = Stack(self.root, saved["compose"])
        previous.start(saved["images"])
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

    def stop_removed_vip(self, state):
        # The previous overlay may already have been replaced on disk. Stop the
        # old container by its exact ID instead of resolving that old overlay.
        for container in state.get("old_vip", []):
            self.run(["docker", "stop", container], "Cannot stop previous VIP holder")

    def previous_facts(self, state, image):
        """Describe the active pair with the candidate's validator."""
        revision = state["confirmed"]
        if revision is None:
            names = (self.root / "managed/active.yml", self.policy / POLICY_NAME)
            if not all(path.is_file() for path in names):
                return None
            revision = self.stage(*(path.read_text() for path in names))
            self.save(state, adopted=revision)
        try:
            return self.validate(revision, image)
        except Failure:
            return None

    def require_routes(self, previous, facts):
        """Queued mail only carries a profile ID. Protect what that ID means."""
        if previous is not None and not route_changes(previous, facts):
            return
        result = Stack(self.root, self.compose).compose_run(
            "exec", "-T", "queue", "postqueue", "-j", check=False
        )
        if result.returncode or result.stdout.strip():
            raise Failure(
                "Delivery accounts or permissions changed, but the queue is not"
                " provably empty"
            )

    def deploy(self, mode, config, policy, abandon=False):
        state = self.state()
        self.check_state(state)
        # Fixed on the first run: an unconfirmed first installation must never
        # become the release that a later failure returns to.
        state.setdefault("existing", (self.root / "compose.yml").exists())
        self.save(state)
        if abandon and state["phase"] == "switching":
            # Operator decision: repair forward, traffic stays held until confirmed.
            self.save(state, phase="failed")
        self.recover(state)
        live = Stack(self.root, state.get("compose") or self.existing_compose())
        if mode == "standalone" and (self.root / ".env").is_file():
            shutil.copy2(self.root / ".env", self.directory / ".env")
        try:
            images = self.build()
            worker = self.pinned().services()["broker"]
            revision, facts, seeds = None, None, []
            if mode == "ansible":
                revision = self.stage(config, policy)
                facts = self.validate(revision, worker)
            else:
                seeds = self.seeds(config, policy, worker)
            known = bool(state["confirmed"] or state["existing"])
            if not known:
                remove(self.snapshot)
            elif state["phase"] != "failed" or not self.snapshot.exists():
                try:
                    self.capture(state)
                except Failure:
                    if not abandon:
                        raise
                    remove(self.snapshot)
            guard = mode == "ansible" and known
            if guard:
                before = self.previous_facts(state, worker)
                live.require_routes(before, facts)
        except Failure:
            self.discard_tags()
            raise
        old_vip = []
        if OVERLAY in live.compose and OVERLAY not in self.compose:
            old_vip = live.compose_run("ps", "--all", "-q", "keepalived").stdout.split()
        switched = mode == "ansible" and self.current() != revision
        self.save(
            state,
            phase="switching",
            mode=mode,
            target=revision,
            attempted=self.compose,
            services=sorted(images),
            old_vip=old_vip,
        )
        try:
            self.stop_traffic()
            if (self.root / "compose.yml").exists():
                live.compose_run("stop", "relay", "egress", message="Cannot pause SMTP")
            if guard:
                live.require_routes(before, facts)
            for path, text, uid, gid in seeds:
                atomic(path, text.encode(), 0o640, uid, gid)
            self.install(self.directory)
            current = Stack(self.root, self.compose)
            if mode == "ansible":
                self.point(revision)
            current.start(images)
            if mode == "ansible":
                current.confirm(facts)
            if OVERLAY in live.compose and OVERLAY not in self.compose:
                self.stop_removed_vip(state)
            all_profiles = Stack(self.root, [*self.compose, "--profile", "*"])
            for optional in {"web", "provisioner"} - set(images):
                all_profiles.compose_run("stop", optional)
        except Failure as error:
            try:
                restored = self.rollback(state)
            except Failure as second:
                raise Failure(
                    f"{error}; rollback failed ({second}), SMTP stays held"
                ) from error
            self.discard_tags()
            if restored:
                raise Failure(f"{error}; previous release restored") from error
            raise Failure(f"{error}; no previous release, SMTP stays held") from error
        self.save(
            state,
            phase="confirmed" if revision else "legacy",
            confirmed=revision,
            facts=facts,
            compose=self.compose,
            existing=True,
        )
        if self.snapshot.exists():
            remove(self.previous)
            os.replace(self.snapshot, self.previous)
        self.release_traffic()
        self.discard_tags()
        if mode == "ansible":
            # Copies for the read-only UI and a manual downgrade. No worker reads
            # them.
            atomic(self.root / "managed/active.yml", config.encode(), 0o640, 0, 11010)
            atomic(self.policy / POLICY_NAME, policy.encode(), 0o640, 0, 11010)
        if OVERLAY in self.compose:
            current.wait_for_vip_probe()
        return {"revision": revision, "switched": switched or bool(seeds)}

    def wait_for_vip_probe(self):
        """Let this node become eligible before another HA node is stopped."""
        for _ in range(self.attempts):
            result = self.compose_run(
                "exec", "-T", "keepalived", "/usr/local/bin/check-relay", check=False
            )
            if result.returncode == 0:
                # keepalived needs five successful probes, two seconds apart.
                time.sleep(6 * self.delay)
                return
            time.sleep(self.delay)
        raise Failure("Release is confirmed, but the VIP probe is not ready")

    def seeds(self, config, policy, image):
        """First standalone start. The UI and provisioner own everything later."""
        active, accounts = self.root / "managed/active.yml", self.policy / POLICY_NAME
        runtime = self.root / "runtime/active.yml"
        if accounts.exists() and (active.exists() or runtime.exists()):
            return []
        if accounts.exists():
            policy = accounts.read_text()
        with tempfile.TemporaryDirectory(dir=self.private) as temporary:
            candidate = Stack(self.root, self.compose)
            candidate.policy = Path(temporary)
            candidate.validate(candidate.stage(config, policy), image)
        files = [(active, config, 0, 11010)]
        draft = self.root / "data/config/draft.yml"
        if not draft.exists():
            files.append((draft, config, 11001, 11011))
        if not accounts.exists():
            # Last: its presence marks a complete first installation.
            files.append((accounts, policy, 0, 11010))
        return files


def route_changes(previous, facts):
    """True when queued mail could change account or lose its permission."""
    if previous["default"] != facts["default"]:
        # Bounces have no route header and use the default profile.
        return True
    for name, old in previous["routes"].items():
        new = facts["routes"].get(name)
        if new is None or new["binding"] != old["binding"]:
            return True
        if not set(old["senders"]) <= set(new["senders"]):
            return True
        if new["recipients"] and (
            not old["recipients"]
            or not set(old["recipients"]) <= set(new["recipients"])
        ):
            return True
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("ansible", "standalone"))
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--abandon-rollback", action="store_true")
    parser.add_argument("--check-state", action="store_true")
    # Keep Compose flags out of argparse; optional positional arguments after
    # interleaved options and "--" are parsed differently on Python 3.11.
    argv = sys.argv[1:]
    compose = []
    if "--" in argv:
        separator = argv.index("--")
        argv, compose = argv[:separator], argv[separator + 1 :]
    arguments = parser.parse_args(argv)
    if not arguments.check_state and (arguments.source is None or not compose):
        parser.error("--source and the Compose command are required for activation")
    stack = Stack(arguments.root, compose, arguments.source)
    os.umask(0o027)
    try:
        if arguments.check_state:
            stack.check_state(stack.state())
            return
        with stack.lock():
            pair = json.load(sys.stdin)
            result = stack.deploy(
                arguments.mode,
                pair["config"],
                pair["policy"],
                arguments.abandon_rollback,
            )
    except Failure as error:
        raise SystemExit(f"Activation stopped: {error}") from None
    print(json.dumps(result))


if __name__ == "__main__":
    main()
