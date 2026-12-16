#!/usr/bin/env python3
"""Docker stand-in for activation and pilot tests. It runs the real validator.

State lives in $FAKE_DOCKER. Files named fail-<step> make a step fail; a file
kill-<step> kills the calling helper once, which simulates a lost session.
"""

import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys

base = Path(os.environ["FAKE_DOCKER"])
root = Path.cwd()
arguments = sys.argv[1:]
state_file = base / "state.json"
state = json.loads(state_file.read_text()) if state_file.exists() else {}


def finish(code=0):
    state_file.write_text(json.dumps(state))
    raise SystemExit(code)


def step(name):
    with (base / "log").open("a") as stream:
        stream.write(name + "\n")
    if (base / ("kill-" + name)).exists():
        (base / ("kill-" + name)).unlink()
        state_file.write_text(json.dumps(state))
        os.kill(os.getppid(), signal.SIGKILL)
        raise SystemExit(1)
    counter = base / ("fail-" + name)
    if counter.exists() and counter.read_text().startswith("after:"):
        # Let the given number of calls pass, then fail for good.
        left = int(counter.read_text()[6:])
        counter.write_text(f"after:{left - 1}" if left else "after:0")
        if not left:
            finish(1)
    elif counter.exists():
        remaining = int(counter.read_text()) - 1
        counter.write_text(str(remaining)) if remaining else counter.unlink()
        finish(1)


def option(name):
    return arguments[arguments.index(name) + 1]


def loaded():
    link = root / "policy/current"
    return os.readlink(link).split("/")[-1] if link.is_symlink() else "legacy"


def digest(text):
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


# Tags are host-wide, containers belong to a project directory.
images = state.setdefault("images", {})
projects = state.setdefault("projects", {})
containers = projects.setdefault(str(root), {})

if arguments[0] == "image":
    if arguments[1] == "inspect":
        known = set(images.values())
        name = arguments[-1]
        if name not in images and name not in known:
            finish(1)
        print(images.get(name, name))
    elif arguments[1] == "tag":
        images[arguments[3]] = images.get(arguments[2], arguments[2])
    elif arguments[1] == "rm":
        images.pop(arguments[2], None)
    else:
        print("\n".join(images))
    finish()
if arguments[0] == "start":
    step("start")
    for data in containers.values():
        if data["id"] == arguments[-1]:
            data["state"] = "running"
            finish()
    finish(1)
if arguments[0] == "stop":
    step("stop")
    for data in containers.values():
        if data["id"] == arguments[-1]:
            data["state"] = "exited"
            finish()
    finish(1)
if arguments[0] == "container":
    step("inspect")
    for group in projects.values():
        for data in group.values():
            if data["id"] == arguments[-1]:
                print(data["image"] if "Image" in option("--format") else data["state"])
                finish()
    finish(1)
if arguments[0] == "run":
    step("validate")
    source = option("--mount").split("src=")[1].split(",")[0]
    assert option("--network") == "none" and "readonly" in option("--mount")
    assert any(a in images and ":stack" in a for a in arguments)
    command = [a.replace("/candidate", source) for a in arguments[-4:]]
    finish(
        subprocess.run(
            [os.environ["FAKE_PYTHON"], *command],
            cwd=os.environ["FAKE_SOURCE"],
            check=False,
        ).returncode
    )
assert arguments[0] == "compose"
action = next(
    a
    for a in arguments
    if a in ("config", "build", "stop", "up", "exec", "ps", "rm", "start", "restart")
)
position = arguments.index(action)
named = {"broker": "worker:1", "relay": "worker:1", "egress": "worker:1"}
named["queue"] = "queue:1"
if "compose.macvlan.yml" in arguments[:position]:
    named["keepalived"] = "keepalived:1"
for overlay in ("compose.build.yml", "compose.images.yml"):
    if overlay in arguments[:position]:
        for service, data in json.loads((root / overlay).read_text())[
            "services"
        ].items():
            named[service] = data["image"]
if action == "config":
    if "json" in arguments:
        print(json.dumps({"services": {k: {"image": v} for k, v in named.items()}}))
elif action == "build":
    step("build")
    release = (root / "compose.yml").read_text()
    for name in named.values():
        images[name] = digest(release + name.split(":")[0])
elif action in ("stop", "start", "restart"):
    step(action)
    for service in arguments[position + 1 :]:
        if service in containers:
            containers[service]["state"] = "exited" if action == "stop" else "running"
    if (base / "replace-egress").exists():
        containers["egress"] = {**containers["egress"], "id": os.urandom(16).hex()}
elif action == "rm":
    for service in arguments[position + 1 :]:
        containers.pop(service, None)
elif action == "ps":
    step("ps")
    for data in [containers.get(s) for s in named if s in arguments[position:]]:
        if data and ("--all" in arguments or data["state"] == "running"):
            print(data["id"])
    if "--services" in arguments:
        running = [s for s, d in containers.items() if d["state"] == "running"]
        print("\n".join(running))
elif action == "up":
    selected = [s for s in named if s in arguments[position:]] or list(named)
    for service in selected:
        containers[service] = {
            "id": os.urandom(16).hex(),
            "image": images[named[service]],
            "state": "running",
            "release": (root / "compose.yml").read_text(),
        }
    state["loaded"] = loaded()
    state["held"] = (root / "runtime/hold").exists()
    step("up")
elif action == "exec":
    if "postqueue" in arguments:
        sys.stdout.write(
            (base / "queue").read_text() if (base / "queue").exists() else ""
        )
    elif "app.revisions" in arguments:
        step("confirm-" + arguments[-2])
        finish(
            0 if state.get("loaded") == arguments[-1] or arguments[-2] == "relay" else 1
        )
    elif "-c" in arguments and "marker" in arguments[-1]:
        step("enqueue")
        (root / "status/mail-attempted").open("x").close()
        (base / "queue").write_text("{}\n")
        step("enqueue-reply")
finish()
