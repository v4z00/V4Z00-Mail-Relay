"""Narrow local activation protocol; no shell, paths, Ansible or secret reads."""

import fcntl
import json
import os
import re
import socket
import stat
import struct
from pathlib import Path
from .bindings import GENERATED_CREDENTIAL, PolicyResolver
from .config import parse, dump, revision
from .revisions import Revisions
from .store import atomic_write

MAX_REQUEST = 256


def read_draft(path):
    path = Path(path)
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fd = os.open(
            path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
        )
    finally:
        os.close(directory)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > 131072:
            raise ValueError("Invalid draft")
        with os.fdopen(fd, closefd=False) as stream:
            text = stream.read(131073)
        if len(text.encode()) > 131072:
            raise ValueError("Invalid draft")
        return text
    finally:
        os.close(fd)


def activate(request, draft, active, bindings, management):
    if management != "standalone":
        raise ValueError("Operator managed")
    if (
        set(request) != {"job", "revision"}
        or request["job"] != "activate"
        or not isinstance(request["revision"], str)
        or not re.fullmatch("[0-9a-f]{64}", request["revision"])
    ):
        raise ValueError("Invalid job")
    text = read_draft(draft)
    if revision(text) != request["revision"]:
        raise ValueError("Stale revision")
    config = bindings.check(parse(text))
    return {"ok": True, "revision": publish(config, Path(active), management)}


def publish(config, active, management):
    # Record before publishing: a crash may keep an unused credential, but
    # cannot leave a successfully activated credential eligible for expiry.
    if management == "standalone":
        for profile in config.profiles:
            filename = Path(profile.secret_file).name
            if (
                profile.secret_file != "/run/secrets/" + filename
                or not GENERATED_CREDENTIAL.fullmatch(filename)
            ):
                continue
            marker = active.parent / ("activated-" + filename)
            if not marker.is_file():
                atomic_write(marker, "activated\n")
    canonical = dump(config)
    atomic_write(active, canonical)
    return revision(canonical)


def client(digest):
    with socket.socket(socket.AF_UNIX) as channel:
        channel.settimeout(5)
        channel.connect("/ipc/activate.sock")
        channel.sendall(
            json.dumps({"job": "activate", "revision": digest}).encode() + b"\n"
        )
        channel.shutdown(socket.SHUT_WR)
        return json.loads(channel.recv(512))


def main():
    os.umask(0o027)
    mode = os.environ.get("MANAGEMENT_MODE", "standalone")
    if mode not in ("standalone", "ansible"):
        raise SystemExit("Invalid management mode")
    bindings = PolicyResolver(allow_versions=mode == "standalone")
    active = Path("/runtime/active.yml")
    activation_lock = active.parent / "activation.lock"
    activation_lock.touch(mode=0o640, exist_ok=True)
    # A stale socket would report a healthy broker before anything is published.
    path = Path("/ipc/activate.sock")
    path.unlink(missing_ok=True)
    # Operator bootstrap is never supplied by the UI. Fail closed on invalid policy.
    with activation_lock.open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if mode == "ansible":
            publish(Revisions().get().config, active, mode)
        elif not active.exists():
            publish(
                bindings.check(parse(Path("/managed/active.yml").read_text())),
                active,
                mode,
            )
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(path))
        os.chmod(path, 0o660)
        server.listen(8)
        while True:
            connection, _ = server.accept()
            with connection:
                connection.settimeout(3)
                try:
                    _, uid, _ = struct.unpack(
                        "3i",
                        connection.getsockopt(
                            socket.SOL_SOCKET, socket.SO_PEERCRED, 12
                        ),
                    )
                    if uid != 11001:
                        raise ValueError("Unauthorized peer")
                    raw = bytearray()
                    while len(raw) <= MAX_REQUEST:
                        chunk = connection.recv(MAX_REQUEST + 1 - len(raw))
                        if not chunk:
                            break
                        raw.extend(chunk)
                    if len(raw) > MAX_REQUEST:
                        raise ValueError("Oversized request")
                    write_mode = (
                        mode
                        if os.environ.get("WEB_READ_ONLY", "false").lower() == "false"
                        else "read_only"
                    )
                    with activation_lock.open("rb") as lock:
                        fcntl.flock(lock, fcntl.LOCK_EX)
                        result = activate(
                            json.loads(raw),
                            "/drafts/config/draft.yml",
                            active,
                            bindings,
                            write_mode,
                        )
                    # Audit only safe facts, independently of the UI attribution.
                    print(
                        json.dumps(
                            {
                                "event": "activated",
                                "peer_uid": uid,
                                "revision": result["revision"],
                            }
                        ),
                        flush=True,
                    )
                except Exception:
                    result = {"ok": False, "error_code": "activation_blocked"}
                try:
                    connection.sendall(json.dumps(result).encode())
                except OSError:
                    pass


if __name__ == "__main__":
    main()
