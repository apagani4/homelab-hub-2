import json
import os
import sqlite3
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from cryptography.fernet import Fernet

MIGRATION = Path(__file__).with_name("001.sql").read_text()


def stamp(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat() if value is not None else None


class Store:
    def __init__(self, directory):
        directory.mkdir(parents=True, exist_ok=True)
        self.directory = directory
        self.path = directory / "hub.sqlite"
        self.path.touch(mode=0o600, exist_ok=True)
        os.chmod(self.path, 0o600)
        key = os.getenv("HUB_KEY")
        if not key:
            path = directory / "instance.key"
            try:
                with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as file:
                    file.write(Fernet.generate_key())
            except FileExistsError:
                pass
            os.chmod(path, 0o600)
            key = path.read_bytes()
        self.cipher = Fernet(key)
        self.generation = 0
        with self.open() as db:
            db.execute("PRAGMA journal_mode=WAL")
            if db.execute("PRAGMA user_version").fetchone()[0] == 0:
                db.executescript(f"""
                    BEGIN IMMEDIATE;
                    {MIGRATION}
                    INSERT INTO entries(id,kind,config,revision)
                    VALUES('local','node','{{"name":"Local node","priority":"essential","stale_after":60}}','local');
                    PRAGMA user_version=1;
                    COMMIT;
                """)

    @contextmanager
    def open(self, path=None, *, immutable=False):
        path = self.path if path is None else path
        if immutable:
            db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        else:
            db = sqlite3.connect(path)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def record(self, row, state, detail, reading=None, now=None):
        now = time.time() if now is None else now
        with self.open() as db:
            db.execute("""
                UPDATE entries SET attempted=?, since=CASE WHEN state=? THEN since ELSE ? END,
                state=?, detail=?, good_at=COALESCE(?,good_at), reading=COALESCE(?,reading)
                WHERE id=? AND revision=?
            """, (now, state, now, state, json.dumps(detail),
                  now if reading is not None else None,
                  json.dumps(reading) if reading is not None else None, row["id"], row["revision"]))

    def export(self, path):
        with tempfile.TemporaryDirectory(dir=self.directory) as workdir:
            snapshot = Path(workdir) / "snapshot.sqlite"
            with self.open(snapshot) as target, self.open() as source:
                source.backup(target)
                target.execute("PRAGMA journal_mode=DELETE")
                target.execute("PRAGMA secure_delete=ON")
                target.execute("PRAGMA temp_store=MEMORY")
                target.execute("DELETE FROM sessions")
                target.execute("DELETE FROM tokens")
                target.execute("UPDATE entries SET secret=NULL")
                target.commit()
                # Keep the rebuilt database on disk and any transient SQLite work in memory.
                target.execute("VACUUM INTO ?", (str(path.resolve()),))

    def restore(self, path, validate_entry):
        with self.open(path, immutable=True) as source, self.open() as target:
            source.execute("PRAGMA trusted_schema=OFF")
            source.execute("PRAGMA query_only=ON")
            schema = "SELECT type,name,sql FROM sqlite_schema ORDER BY type,name"
            if (source.execute("PRAGMA user_version").fetchone()[0] != 1
                    or source.execute(schema).fetchall() != target.execute(schema).fetchall()
                    or source.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
                    or source.execute("SELECT COUNT(*) FROM admin").fetchone()[0] != 1
                    or source.execute("SELECT COUNT(*) FROM entries WHERE id='local' AND kind='node'").fetchone()[0] != 1
                    or source.execute("SELECT COUNT(*) FROM tokens").fetchone()[0]
                    or source.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
                    or source.execute("SELECT COUNT(*) FROM entries WHERE secret IS NOT NULL").fetchone()[0]):
                raise ValueError("Invalid backup")
            for row in source.execute("SELECT * FROM entries"):
                validate_entry(row)
            source.backup(target)
        self.generation += 1


def entry_config(row):
    config = json.loads(row["config"])
    if row["kind"] != "tcp":
        config.pop("port", None)
    return config


def observation(row, now=None):
    now = time.time() if now is None else now
    config = entry_config(row)
    state = row["state"] or "unknown"
    since = row["since"]
    detail = json.loads(row["detail"]) if row["detail"] else {}
    if row["kind"] == "node" and row["good_at"] is not None:
        deadline = row["good_at"] + config["stale_after"]
        if now >= deadline:
            state, since = "stale", deadline
            detail = {"reason": "No node report received within the configured threshold"}
    return {
        **config, "id": row["id"], "kind": row["kind"], "state": state,
        "has_token": row["secret"] is not None, "detail": detail, "since": stamp(since),
        "attempted_at": stamp(row["attempted"]), "last_known_at": stamp(row["good_at"]),
        "age_seconds": max(0, int(now - row["good_at"])) if row["good_at"] is not None else None,
        "last_known": json.loads(row["reading"]) if row["reading"] else None,
    }
