import fcntl
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .config import parse, dump, revision


def atomic_write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".pending-")
    try:
        os.fchmod(fd, int(os.environ.get("DATA_FILE_MODE", "600"), 8))
        with os.fdopen(fd, "w") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(name):
            os.unlink(name)


class Conflict(Exception):
    pass


class Store:
    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        # The provisioner takes this same lock through a read-only mount.
        with self.lock():
            pass

    @contextmanager
    def lock(self):
        fd = os.open(self.root / ".lock", os.O_CREAT | os.O_NOFOLLOW, 0o640)
        with os.fdopen(fd, "rb") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            yield

    def read(self, active=False):
        path = self.root / ("active.yml" if active else "draft.yml")
        text = path.read_text() if path.exists() else ""
        return {"yaml": text, "revision": revision(text)}

    def save(self, text: str, expected: str):
        config = parse(text)
        normalized = dump(config)
        with self.lock():
            old = self.read()
            if old["revision"] != expected:
                raise Conflict("Entwurf wurde inzwischen geändert. Bitte neu laden.")
            from .bindings import generated_credential
            from .provisioning import Rejected, client

            old_profiles = parse(old["yaml"]).profiles if old["yaml"] else []
            for profile in config.profiles:
                if generated_credential(profile) and profile not in old_profiles:
                    # Check newly introduced bindings while cleanup is excluded.
                    # Stale browser drafts can outlive the unsaved grace period.
                    try:
                        client(
                            {"job": "account-metadata", "profile": profile.model_dump()}
                        )
                    except Rejected as exc:
                        raise ValueError("Invalid generated account binding") from exc
            self.snapshot(old["yaml"])
            self.snapshot(normalized)
            atomic_write(self.root / "draft.yml", normalized)
            return self.read()

    def snapshot(self, text):
        if text:
            atomic_write(self.root / "history" / f"{revision(text)}.yml", text)
            from .bundle import export_bundle

            export_bundle(parse(text), self.root / "history" / revision(text))
