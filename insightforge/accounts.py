"""Accounts, passwords, sign-in sessions and rate limits."""

import hashlib
import hmac
import re
import secrets
import sqlite3
import threading
import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .database import Database, now

SESSION_DAYS = 14
GUEST_HOURS = 24
MIN_PASSWORD = 10
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_SCRYPT = {"n": 2**15, "r": 8, "p": 3, "maxmem": 64 * 1024 * 1024}


class AccountError(ValueError):
    """The message is safe to show to the user."""


@dataclass(frozen=True)
class User:
    id: str
    email: str | None
    is_guest: bool


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}${hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT).hex()}"


def check_password(password: str, stored: str) -> bool:
    salt, expected = stored.split("$")
    actual = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), **_SCRYPT)
    return hmac.compare_digest(actual, bytes.fromhex(expected))


_NOBODY = hash_password(secrets.token_hex(16))


def _token_hash(token: str) -> str:
    # Only the hash is stored, so a leaked database cannot be used to sign in.
    return hashlib.sha256(token.encode()).hexdigest()


def _valid_password(password: str) -> str:
    if len(password) < MIN_PASSWORD:
        raise AccountError(f"Use a password with at least {MIN_PASSWORD} characters.")
    return password


class Accounts:
    def __init__(self, db: Database):
        self.db = db

    def register(self, email: str, password: str) -> User:
        email = email.strip().lower()
        if not _EMAIL.fullmatch(email) or len(email) > 254:
            raise AccountError("Enter a valid email address.")
        user = User(str(uuid.uuid4()), email, False)
        hashed = hash_password(_valid_password(password))
        try:
            with self.db.open() as db:
                first = not db.execute("SELECT 1 FROM users WHERE is_guest = 0").fetchone()
                db.execute("INSERT INTO users VALUES (?,?,?,0,?)", (user.id, email, hashed, now()))
                if first:
                    # Files from version 1.0, before accounts existed, belong to whoever set the app up.
                    db.execute("UPDATE files SET user_id = ? WHERE user_id IS NULL", (user.id,))
                    db.execute("UPDATE runs SET user_id = ? WHERE user_id IS NULL", (user.id,))
        except sqlite3.IntegrityError as exc:
            raise AccountError("There is already an account with this email. Sign in instead.") from exc
        return user

    def guest(self) -> User:
        user = User(str(uuid.uuid4()), None, True)
        with self.db.open() as db:
            db.execute("INSERT INTO users VALUES (?,NULL,NULL,1,?)", (user.id, now()))
        return user

    def expired_guests(self) -> list[str]:
        limit = (datetime.now(UTC) - timedelta(hours=GUEST_HOURS)).isoformat(timespec="seconds")
        with self.db.open() as db:
            return [r["id"] for r in db.execute("SELECT id FROM users WHERE is_guest = 1 AND created < ?", (limit,))]

    def login(self, email: str, password: str) -> User:
        with self.db.open() as db:
            row = db.execute("SELECT * FROM users WHERE email = ?", (email.strip().lower(),)).fetchone()
        # Do the same work for unknown emails, so response time does not reveal who has an account.
        correct = check_password(password, row["password"] if row else _NOBODY)
        if not row or not correct:
            raise AccountError("The email or password is wrong.")
        return User(row["id"], row["email"], False)

    def start_session(self, user: User) -> str:
        token = secrets.token_urlsafe(32)
        life = timedelta(hours=GUEST_HOURS) if user.is_guest else timedelta(days=SESSION_DAYS)
        with self.db.open() as db:
            db.execute("DELETE FROM sessions WHERE expires < ?", (now(),))
            expires = (datetime.now(UTC) + life).isoformat(timespec="seconds")
            db.execute("INSERT INTO sessions VALUES (?,?,?)", (_token_hash(token), user.id, expires))
        return token

    def user_for(self, token: str | None) -> User | None:
        if not token:
            return None
        with self.db.open() as db:
            row = db.execute(
                "SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token = ? AND s.expires > ?",
                (_token_hash(token), now()),
            ).fetchone()
        return User(row["id"], row["email"], bool(row["is_guest"])) if row else None

    def end_session(self, token: str | None) -> None:
        if token:
            with self.db.open() as db:
                db.execute("DELETE FROM sessions WHERE token = ?", (_token_hash(token),))

    def set_password(self, user_id: str, password: str) -> None:
        """Change the password and sign out every device."""
        hashed = hash_password(_valid_password(password))
        with self.db.open() as db:
            db.execute("UPDATE users SET password = ? WHERE id = ?", (hashed, user_id))
            db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))

    def find(self, email: str) -> str | None:
        with self.db.open() as db:
            row = db.execute("SELECT id FROM users WHERE email = ?", (email.strip().lower(),)).fetchone()
        return row["id"] if row else None


class RateLimiter:
    """Counts recent events per key, in memory. Enough for one server process."""

    def __init__(self) -> None:
        self._events: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str, limit: int, seconds: int) -> bool:
        moment = time.monotonic()
        with self._lock:
            if len(self._events) > 10_000:
                stale = [k for k, v in self._events.items() if not v or v[-1] < moment - 86_400]
                for k in stale:
                    del self._events[k]
            events = self._events[key]
            while events and events[0] <= moment - seconds:
                events.popleft()
            if len(events) >= limit:
                return False
            events.append(moment)
            return True
