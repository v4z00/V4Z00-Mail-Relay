#!/usr/bin/env python3
"""Docker stand-in for activation and pilot tests. It runs the real validator.

State lives in $FAKE_DOCKER. Files named fail-<step> make a step fail; a file
kill-<step> kills the calling helper once, which simulates a lost session.
"""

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
    if counter.exists():
        remaining = int(counter.read_text()) - 1
        counter.write_text(str(remaining)) if remaining else counter.unlink()
        finish(1)


def loaded():
    link = root / "policy/current"
    return os.readlink(link).split("/")[-1] if link.is_symlink() else "legacy"


if arguments[0] == "image":
    images = state.setdefault("images", {"worker:1": "old"})
    if arguments[1] == "inspect":
        print(images[arguments[-1]])
    else:
        images[arguments[3]] = arguments[2]
    finish()
if arguments[0] == "run":
    step("validate")
    source = next(a for a in arguments if a.startswith("type=bind"))
    source = source.split("src=")[1].split(",")[0]
    assert (
        "--network" in arguments
        and "none" in arguments
        and "readonly" in str(arguments)
    )
    command = [a.replace("/candidate", source) for a in arguments[-4:]]
    finish(
        subprocess.run(
            [sys.executable, *command], cwd=os.environ["FAKE_SOURCE"], check=False
        ).returncode
    )
assert arguments[0] == "compose"
action = next(
    a
    for a in arguments
    if a in ("config", "build", "stop", "up", "exec", "ps", "rm", "start", "restart")
)
if action == "config":
    if "--images" in arguments:
        print("worker:1")
    elif "json" in arguments:
        print(json.dumps({"services": {"broker": {"image": "worker:1"}}}))
elif action == "build":
    step("build")
    state.setdefault("images", {})["worker:1"] = "new"
elif action in ("stop", "start", "restart"):
    step(action)
    if arguments[-1] == "egress":
        state["egress"] = action == "start"
elif action == "ps":
    print("relay\nqueue" + ("\negress" if state.get("egress", True) else ""))
elif action == "up":
    step("up")
    state["loaded"] = loaded()
    state["running_image"] = state.get("images", {}).get("worker:1")
    state["held"] = (root / "runtime/hold").exists()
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
    elif (
        "-c" in arguments
        and "pilot_message" not in arguments[-1]
        and "marker" in arguments[-1]
    ):
        step("enqueue")
        (root / "status/mail-attempted").open("x").close()
        (base / "queue").write_text("{}\n")
        step("enqueue-reply")
finish()
