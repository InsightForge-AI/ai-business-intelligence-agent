"""SQLite access and table definitions."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY, email TEXT UNIQUE, password TEXT, is_guest INT NOT NULL DEFAULT 0, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, expires TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS files (id TEXT PRIMARY KEY, name TEXT, size INT, created TEXT);
CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, created TEXT, question TEXT, result TEXT);
"""


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: Path):
        self.path = path
        with self.open() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript(SCHEMA)
            # Version 1.0 had no accounts. Add the new columns to databases it created.
            self._add_column(db, "files", "user_id", "TEXT REFERENCES users(id) ON DELETE CASCADE")
            self._add_column(db, "runs", "user_id", "TEXT REFERENCES users(id) ON DELETE CASCADE")
            self._add_column(db, "runs", "saved", "INT NOT NULL DEFAULT 0")
            db.execute("CREATE INDEX IF NOT EXISTS files_by_user ON files(user_id)")
            db.execute("CREATE INDEX IF NOT EXISTS runs_by_user ON runs(user_id)")

    @staticmethod
    def _add_column(db: sqlite3.Connection, table: str, name: str, kind: str) -> None:
        if name not in {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")

    @contextmanager
    def open(self) -> Iterator[sqlite3.Connection]:
        """One transaction: committed on success, rolled back on error, always closed."""
        connection = sqlite3.connect(self.path, timeout=15)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            with connection:
                yield connection
        finally:
            connection.close()
