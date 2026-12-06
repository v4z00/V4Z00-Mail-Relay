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

    @contextmanager
    def lock(self):
        with (self.root / ".lock").open("a") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            yield

    def read(self, active=False):
        path = self.root / ("active.yml" if active else "draft.yml")
        text = path.read_text() if path.exists() else ""
        return {"yaml": text, "revision": revision(text)}

    def save(self, text: str, expected: str):
        normalized = dump(parse(text))
        with self.lock():
            old = self.read()
            if old["revision"] != expected:
                raise Conflict("Entwurf wurde inzwischen geändert. Bitte neu laden.")
            self.snapshot(old["yaml"])
            self.snapshot(normalized)
            atomic_write(self.root / "draft.yml", normalized)
            return self.read()

    def snapshot(self, text):
        if text:
            atomic_write(self.root / "history" / f"{revision(text)}.yml", text)
            from .bundle import export_bundle

            export_bundle(parse(text), self.root / "history" / revision(text))
