"""Uploaded files on disk, with their details and past answers in SQLite."""

import json
import logging
import sqlite3
import threading
import uuid
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from . import ingest, schema
from .schema import Schema

log = logging.getLogger(__name__)


@dataclass
class Source:
    id: str
    name: str
    kind: str  # "table", "reviews" or "document"
    size: int
    created: str
    table: pd.DataFrame | None
    schema: Schema | None
    pages: list[str]

    def summary(self) -> dict:
        out: dict = {"id": self.id, "name": self.name, "kind": self.kind, "size": self.size, "created": self.created}
        if self.table is None:
            return out | {"pages": len(self.pages)}
        out |= {"rows": len(self.table), "measures": self.schema.measures, "dimensions": self.schema.dimensions}
        if self.schema.date:
            dates = self.table[self.schema.date].dropna()
            out |= {"from": f"{dates.min():%Y-%m-%d}", "to": f"{dates.max():%Y-%m-%d}"}
        return out


class Store:
    def __init__(self, root: Path):
        self.files = root / "files"
        self.files.mkdir(parents=True, exist_ok=True)
        self.db = root / "insightforge.db"
        self._cache: dict[str, Source] = {}
        self._lock = threading.RLock()
        with self._connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS files (id TEXT PRIMARY KEY, name TEXT, size INT, created TEXT)")
            db.execute(
                "CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, created TEXT, question TEXT, result TEXT)"
            )

    def _connect(self):
        connection = sqlite3.connect(self.db)

        class Session(closing):
            def __exit__(self, *exc):
                if exc[0] is None:
                    connection.commit()
                super().__exit__(*exc)

        return Session(connection)

    def _path(self, file_id: str, name: str) -> Path:
        # The stored name comes only from our own id and a known extension, never from user input.
        return self.files / f"{uuid.UUID(file_id)}{Path(name).suffix.lower()}"

    def add(self, name: str, content: bytes) -> Source:
        """Save a file. Nothing is kept if it cannot be read."""
        name = Path(name.replace("\\", "/")).name or "upload"
        if Path(name).suffix.lower() not in ingest.SUPPORTED:
            raise ingest.IngestError(f"Unsupported file type. Use one of: {', '.join(sorted(ingest.SUPPORTED))}")
        file_id, created = str(uuid.uuid4()), datetime.now(UTC).isoformat(timespec="seconds")
        path = self._path(file_id, name)
        path.write_bytes(content)
        try:
            source = self._load(file_id, name, len(content), created)
        except Exception:
            path.unlink(missing_ok=True)
            raise
        with self._lock, self._connect() as db:
            db.execute("INSERT INTO files VALUES (?,?,?,?)", (file_id, name, len(content), created))
            self._cache[file_id] = source
        return source

    def _load(self, file_id: str, name: str, size: int, created: str) -> Source:
        loaded = ingest.load(self._path(file_id, name))
        if loaded.table is None:
            return Source(file_id, name, "document", size, created, None, None, loaded.pages)
        inferred = schema.infer(loaded.table)
        kind = "reviews" if inferred.is_reviews else "table"
        return Source(file_id, name, kind, size, created, loaded.table, inferred, [])

    def all(self) -> list[Source]:
        with self._lock:
            with self._connect() as db:
                rows = db.execute("SELECT id, name, size, created FROM files ORDER BY created, rowid").fetchall()
            for file_id, name, size, created in rows:
                if file_id not in self._cache:
                    try:
                        self._cache[file_id] = self._load(file_id, name, size, created)
                    except (ingest.IngestError, OSError):
                        log.warning("Skipping %s: its stored copy is missing or unreadable", name)
            return [self._cache[row[0]] for row in rows if row[0] in self._cache]

    def delete(self, file_id: str) -> bool:
        with self._lock, self._connect() as db:
            row = db.execute("SELECT name FROM files WHERE id = ?", (file_id,)).fetchone()
            if not row:
                return False
            db.execute("DELETE FROM files WHERE id = ?", (file_id,))
            self._cache.pop(file_id, None)
            self._path(file_id, row[0]).unlink(missing_ok=True)
        return True

    def save_run(self, question: str, result: dict) -> str:
        run_id = str(uuid.uuid4())
        with self._connect() as db:
            now = datetime.now(UTC).isoformat(timespec="seconds")
            db.execute("INSERT INTO runs VALUES (?,?,?,?)", (run_id, now, question, json.dumps(result)))
        return run_id

    def runs(self, limit: int = 20) -> list[dict]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT id, created, question, result FROM runs ORDER BY rowid DESC LIMIT ?", (limit,)
            ).fetchall()
        return [{"id": r[0], "created": r[1], "question": r[2], "result": json.loads(r[3])} for r in rows]
