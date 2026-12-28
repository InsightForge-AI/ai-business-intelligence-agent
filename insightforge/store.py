"""Each user's files and past answers. Every query is limited to one user."""

import json
import logging
import threading
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from . import ingest, schema
from .database import Database, now
from .schema import Schema

log = logging.getLogger(__name__)
CACHED_FILES = 24


@dataclass
class Source:
    id: str
    name: str
    kind: str  # "table", "reviews", "document" or "image"
    size: int
    created: str
    path: Path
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


class QuotaError(ValueError):
    """The user has reached a storage limit. The message is safe to show."""


class Store:
    def __init__(self, root: Path, max_files: int = 20, max_total_mb: int = 100):
        self.files = root / "files"
        self.files.mkdir(parents=True, exist_ok=True)
        self.db = Database(root / "insightforge.db")
        self.max_files, self.max_total = max_files, max_total_mb * 1024 * 1024
        self._cache: OrderedDict[str, Source] = OrderedDict()  # shared, so memory use stays bounded
        self._lock = threading.RLock()

    # Files

    def _path(self, file_id: str, name: str) -> Path:
        # The stored name comes only from our own id and a known extension, never from user input.
        return self.files / f"{uuid.UUID(file_id)}{Path(name).suffix.lower()}"

    def add(self, user_id: str, name: str, content: bytes) -> Source:
        """Save a file. Nothing is kept if it cannot be read."""
        name = Path(name.replace("\\", "/")).name[:200] or "upload"
        if Path(name).suffix.lower() not in ingest.SUPPORTED:
            raise ingest.IngestError(f"Unsupported file type. Use one of: {', '.join(sorted(ingest.SUPPORTED))}")
        self._check_quota(user_id, len(content))
        file_id, created = str(uuid.uuid4()), now()
        path = self._path(file_id, name)
        path.write_bytes(content)
        try:
            source = self._load(file_id, name, len(content), created)
            with self._lock:
                self._check_quota(user_id, len(content))
                with self.db.open() as db:
                    db.execute(
                        "INSERT INTO files (id, name, size, created, user_id) VALUES (?,?,?,?,?)",
                        (file_id, name, len(content), created, user_id),
                    )
                self._remember(source)
        except Exception:
            path.unlink(missing_ok=True)
            raise
        return source

    def _check_quota(self, user_id: str, extra: int) -> None:
        with self.db.open() as db:
            row = db.execute(
                "SELECT COUNT(*) AS n, COALESCE(SUM(size), 0) AS total FROM files WHERE user_id = ?", (user_id,)
            ).fetchone()
        if row["n"] >= self.max_files:
            raise QuotaError(f"You can keep up to {self.max_files} files. Remove one and try again.")
        if row["total"] + extra > self.max_total:
            raise QuotaError(f"Your files would exceed {self.max_total // 1024**2} MB. Remove some and try again.")

    def _load(self, file_id: str, name: str, size: int, created: str) -> Source:
        path = self._path(file_id, name)
        loaded = ingest.load(path)
        if loaded.table is None:
            kind = "image" if path.suffix in ingest.IMAGE_TYPES else "document"
            return Source(file_id, name, kind, size, created, path, None, None, loaded.pages)
        inferred = schema.infer(loaded.table)
        kind = "reviews" if inferred.is_reviews else "table"
        return Source(file_id, name, kind, size, created, path, loaded.table, inferred, [])

    def _remember(self, source: Source) -> None:
        self._cache[source.id] = source
        self._cache.move_to_end(source.id)
        while len(self._cache) > CACHED_FILES:
            self._cache.popitem(last=False)

    def all(self, user_id: str) -> list[Source]:
        with self.db.open() as db:
            rows = db.execute(
                "SELECT id, name, size, created FROM files WHERE user_id = ? ORDER BY created, rowid", (user_id,)
            ).fetchall()
        sources = []
        for row in rows:
            with self._lock:
                source = self._cache.get(row["id"])
            if source is None:
                try:
                    source = self._load(*row)
                except (ingest.IngestError, OSError):
                    log.warning("Skipping file %s: its stored copy is missing or unreadable", row["id"])
                    continue
            with self._lock:
                self._remember(source)
            sources.append(source)
        return sources

    def delete(self, user_id: str, file_id: str) -> bool:
        with self.db.open() as db:
            row = db.execute("SELECT name FROM files WHERE id = ? AND user_id = ?", (file_id, user_id)).fetchone()
            if not row:
                return False
            db.execute("DELETE FROM files WHERE id = ?", (file_id,))
        self._forget(file_id, row["name"])
        return True

    def _forget(self, file_id: str, name: str) -> None:
        with self._lock:
            self._cache.pop(file_id, None)
        self._path(file_id, name).unlink(missing_ok=True)

    def delete_user(self, user_id: str) -> None:
        """Remove the account, its sessions, its history and its files."""
        with self.db.open() as db:
            files = db.execute("SELECT id, name FROM files WHERE user_id = ?", (user_id,)).fetchall()
            db.execute("DELETE FROM users WHERE id = ?", (user_id,))  # the rest goes with it
        for row in files:
            self._forget(row["id"], row["name"])

    # History

    def save_run(self, user_id: str, question: str, result: dict) -> str:
        run_id = str(uuid.uuid4())
        with self.db.open() as db:
            db.execute(
                "INSERT INTO runs (id, created, question, result, user_id) VALUES (?,?,?,?,?)",
                (run_id, now(), question, json.dumps(result, ensure_ascii=False), user_id),
            )
        return run_id

    def runs(self, user_id: str, search: str = "", saved: bool = False, limit: int = 50, offset: int = 0) -> list[dict]:
        """A page of history, newest first, without the full results."""
        pattern = "%" + search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        with self.db.open() as db:
            rows = db.execute(
                "SELECT id, created, question, saved FROM runs WHERE user_id = ? AND saved >= ? "
                "AND (question LIKE ? ESCAPE '\\' OR json_extract(result, '$.answer') LIKE ? ESCAPE '\\') "
                "ORDER BY rowid DESC LIMIT ? OFFSET ?",
                (user_id, int(saved), pattern, pattern, limit, offset),
            ).fetchall()
        return [{**dict(r), "saved": bool(r["saved"])} for r in rows]

    def full_runs(self, user_id: str, run_id: str | None = None, saved: bool = False) -> list[dict]:
        query, values = "SELECT * FROM runs WHERE user_id = ? AND saved >= ?", [user_id, int(saved)]
        if run_id:
            query, values = query + " AND id = ?", [*values, run_id]
        with self.db.open() as db:
            rows = db.execute(query + " ORDER BY rowid DESC", values).fetchall()
        return [
            {"id": r["id"], "created": r["created"], "question": r["question"], "saved": bool(r["saved"]),
             **json.loads(r["result"])}
            for r in rows
        ]  # fmt: skip

    def mark_saved(self, user_id: str, run_id: str, saved: bool) -> bool:
        with self.db.open() as db:
            done = db.execute("UPDATE runs SET saved = ? WHERE id = ? AND user_id = ?", (int(saved), run_id, user_id))
        return done.rowcount > 0

    def delete_runs(self, user_id: str, run_id: str | None = None) -> int:
        """Delete one answer, or everything that is not saved."""
        with self.db.open() as db:
            if run_id:
                return db.execute("DELETE FROM runs WHERE id = ? AND user_id = ?", (run_id, user_id)).rowcount
            return db.execute("DELETE FROM runs WHERE saved = 0 AND user_id = ?", (user_id,)).rowcount
