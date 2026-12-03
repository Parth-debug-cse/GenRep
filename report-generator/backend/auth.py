"""Local account and bearer-token authentication for the report service."""

import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


AUTH_DATABASE_PATH = Path(
    os.getenv("GENREP_KNOWLEDGE_DIR", str(Path.home() / ".genrep" / "knowledge"))
).expanduser() / "accounts.sqlite3"
SESSION_TTL_SECONDS = 30 * 24 * 60 * 60
_USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,64}$")
_SCRYPT_N = 2**14


def _connect() -> sqlite3.Connection:
    AUTH_DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(AUTH_DATABASE_PATH, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY,
            username TEXT NOT NULL UNIQUE COLLATE NOCASE,
            password_hash BLOB NOT NULL,
            password_salt BLOB NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS sessions (
            token_hash TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            expires_at REAL NOT NULL
        )
        """
    )
    connection.execute("PRAGMA foreign_keys=ON")
    return connection


@contextmanager
def _connection() -> Iterator[sqlite3.Connection]:
    connection = _connect()
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def _hash_password(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=8, p=1, dklen=32
    )


def _new_session(connection: sqlite3.Connection, user_id: str) -> str:
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode("ascii")).hexdigest()
    connection.execute(
        "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
        (token_hash, user_id, time.time() + SESSION_TTL_SECONDS),
    )
    return token


def register(username: str, password: str) -> dict:
    """Create an account and return its initial bearer token."""
    username = username.strip()
    if not _USERNAME_RE.fullmatch(username):
        raise ValueError("Username must be 3-64 letters, numbers, dots, dashes, or underscores.")
    if len(password) < 12 or len(password) > 1024:
        raise ValueError("Password must be between 12 and 1024 characters.")

    user_id = str(uuid.uuid4())
    salt = secrets.token_bytes(16)
    password_hash = _hash_password(password, salt)
    try:
        with _connection() as connection:
            connection.execute(
                """
                INSERT INTO users (id, username, password_hash, password_salt)
                VALUES (?, ?, ?, ?)
                """,
                (user_id, username, password_hash, salt),
            )
            token = _new_session(connection, user_id)
    except sqlite3.IntegrityError as exc:
        raise ValueError("That username is already registered.") from exc
    return {
        "access_token": token,
        "token_type": "bearer",
        "username": username,
        "user_id": user_id,
    }


def login(username: str, password: str) -> dict | None:
    """Authenticate credentials and return a fresh bearer token."""
    with _connection() as connection:
        user = connection.execute(
            "SELECT id, username, password_hash, password_salt FROM users WHERE username = ?",
            (username.strip(),),
        ).fetchone()
        if user is None:
            return None
        candidate = _hash_password(password, user["password_salt"])
        if not hmac.compare_digest(candidate, user["password_hash"]):
            return None
        token = _new_session(connection, user["id"])
        return {
            "access_token": token,
            "token_type": "bearer",
            "username": user["username"],
            "user_id": user["id"],
        }


def authenticate(token: str) -> dict | None:
    """Return the account owning a valid, unexpired bearer token."""
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with _connection() as connection:
        row = connection.execute(
            """
            SELECT u.id, u.username
            FROM sessions s JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = ? AND s.expires_at > ?
            """,
            (token_hash, time.time()),
        ).fetchone()
    return dict(row) if row else None


def revoke(token: str) -> None:
    """Revoke one bearer token."""
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with _connection() as connection:
        connection.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
