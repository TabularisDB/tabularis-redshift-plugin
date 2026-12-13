"""Bounded local snapshots of catalog metadata across plugin processes."""

from contextlib import closing, contextmanager
import os
from pathlib import Path
import sqlite3
import sys
import time


MAX_BYTES = 8 * 1024 * 1024
MAX_ENTRIES = 128


def default_path():
    if sys.platform == "darwin":
        root = Path.home() / "Library" / "Caches"
    elif sys.platform == "win32":
        root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        root = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return root / "tabularis" / "amazon-redshift" / "catalog-v1.sqlite3"


class CatalogStore:
    def __init__(self, path):
        self.path = Path(path)

    @contextmanager
    def connect(self):
        self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        if self.path.is_symlink():
            raise OSError("A catalog cache file must not be a symbolic link")
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(self.path, flags, 0o600)
        os.close(fd)
        with closing(sqlite3.connect(self.path, timeout=0.25)) as db, db:
            db.execute("PRAGMA secure_delete = ON")
            db.execute("""CREATE TABLE IF NOT EXISTS snapshot (
                owner TEXT NOT NULL, scope TEXT NOT NULL, created REAL NOT NULL,
                minutes REAL NOT NULL, payload BLOB NOT NULL,
                PRIMARY KEY (owner, scope))""")
            db.execute("CREATE TABLE IF NOT EXISTS revision (counter INTEGER NOT NULL)")
            yield db

    @staticmethod
    def read_revision(db):
        return db.execute("SELECT COALESCE(MAX(counter), 0) FROM revision").fetchone()[0]

    def revision(self):
        try:
            with self.connect() as db:
                return self.read_revision(db)
        except (OSError, sqlite3.Error):
            return None

    def get(self, owner, scope, minutes):
        now = time.time()
        try:
            with self.connect() as db:
                db.execute("BEGIN")
                revision = self.read_revision(db)
                row = db.execute("""SELECT created, minutes, payload FROM snapshot
                    WHERE owner = ? AND scope = ?""", (owner, scope)).fetchone()
                if row and 0 <= (now - row[0]) / 60 < min(minutes, row[1]):
                    return revision, row
                return revision, None
        except (OSError, sqlite3.Error):
            return None, None

    def put(self, owner, scope, revision, minutes, payload):
        if revision is None or len(payload) > MAX_BYTES:
            return
        now = time.time()
        try:
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                if self.read_revision(db) != revision:
                    return False
                db.execute("DELETE FROM snapshot WHERE created > ? OR (? - created) / 60 >= minutes", (now, now))
                db.execute("INSERT OR REPLACE INTO snapshot VALUES (?, ?, ?, ?, ?)",
                           (owner, scope, now, minutes, payload))
                db.execute("""DELETE FROM snapshot WHERE rowid IN (
                    SELECT rowid FROM (
                        SELECT rowid, ROW_NUMBER() OVER sorted AS n,
                               SUM(length(payload)) OVER sorted AS bytes
                        FROM snapshot WINDOW sorted AS (ORDER BY created DESC, rowid DESC)
                    ) WHERE n > ? OR bytes > ?)""", (MAX_ENTRIES, MAX_BYTES))
        except (OSError, sqlite3.Error):
            pass

    def invalidate(self, owner):
        try:
            self.path.lstat()
        except FileNotFoundError:
            return True
        except OSError:
            return False
        try:
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("INSERT INTO revision SELECT 0 WHERE NOT EXISTS (SELECT 1 FROM revision)")
                db.execute("UPDATE revision SET counter = counter + 1")
                db.execute("DELETE FROM snapshot WHERE owner = ?", (owner,))
        except (OSError, sqlite3.Error):
            return False
        return True
