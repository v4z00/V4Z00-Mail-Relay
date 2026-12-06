"""Parameter-bound local change log; no accounts or application passwords."""

import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path


class Audit:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with self.db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS audit (
                id INTEGER PRIMARY KEY, at REAL NOT NULL, actor TEXT NOT NULL,
                action TEXT NOT NULL, target TEXT NOT NULL)""")
        path.chmod(0o600)

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def record(self, actor, action, target=""):
        with self.db() as db:
            db.execute(
                "INSERT INTO audit(at,actor,action,target) VALUES(?,?,?,?)",
                (time.time(), actor, action, target),
            )

    def history(self):
        with self.db() as db:
            return [
                dict(r)
                for r in db.execute(
                    "SELECT id,at,actor,action,target FROM audit ORDER BY id DESC LIMIT 200"
                )
            ]
