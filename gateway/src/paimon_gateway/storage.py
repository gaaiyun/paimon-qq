from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


_PAIRING_CODE_DIGEST_KEY = "pairing_code_digest_v1"
_PAIRING_CODE_BOOTSTRAP_DIGEST_KEY = "pairing_code_bootstrap_digest_v1"


@dataclass(frozen=True, slots=True)
class Device:
    id: int
    name: str
    created_at: int
    last_seen_at: int


class Storage:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(path, check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._connection:
            self._connection.execute("PRAGMA journal_mode=WAL")
            self._connection.execute("PRAGMA foreign_keys=ON")
            self._connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS devices (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    token_hash TEXT NOT NULL UNIQUE,
                    created_at INTEGER NOT NULL,
                    last_seen_at INTEGER NOT NULL,
                    revoked_at INTEGER
                );
                """
            )

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    def initialize_pairing_code(self, configured_code: str) -> None:
        """Seed pairing auth or adopt an explicit administrator-side rotation.

        Runtime rotations update only the active digest.  The separate bootstrap
        digest lets a later environment-variable change deliberately override the
        runtime value without reverting it on every ordinary restart.
        """
        digest = token_hash(configured_code)
        now = int(time.time())
        with self._lock, self._connection:
            rows = self._connection.execute(
                "SELECT key, value FROM settings WHERE key IN (?, ?)",
                (_PAIRING_CODE_DIGEST_KEY, _PAIRING_CODE_BOOTSTRAP_DIGEST_KEY),
            ).fetchall()
            values = {str(row["key"]): str(row["value"]) for row in rows}
            active_digest = values.get(_PAIRING_CODE_DIGEST_KEY)
            bootstrap_digest = values.get(_PAIRING_CODE_BOOTSTRAP_DIGEST_KEY)
            if (
                active_digest is not None
                and bootstrap_digest is not None
                and hmac.compare_digest(bootstrap_digest, digest)
            ):
                return
            self._connection.executemany(
                """
                INSERT INTO settings(key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (
                    (_PAIRING_CODE_DIGEST_KEY, digest, now),
                    (_PAIRING_CODE_BOOTSTRAP_DIGEST_KEY, digest, now),
                ),
            )

    def pairing_code_matches(self, presented: str) -> bool:
        if not presented:
            return False
        expected = self.get_setting(_PAIRING_CODE_DIGEST_KEY)
        if expected is None:
            return False
        return hmac.compare_digest(expected, token_hash(presented))

    def rotate_pairing_code(self) -> str:
        code = secrets.token_urlsafe(24)
        self.set_setting(_PAIRING_CODE_DIGEST_KEY, token_hash(code))
        return code

    def create_device(self, name: str) -> tuple[Device, str]:
        raw_token = secrets.token_urlsafe(32)
        digest = token_hash(raw_token)
        now = int(time.time())
        normalized_name = name.strip()[:80] or "未命名设备"
        with self._lock, self._connection:
            cursor = self._connection.execute(
                """
                INSERT INTO devices(name, token_hash, created_at, last_seen_at)
                VALUES (?, ?, ?, ?)
                """,
                (normalized_name, digest, now, now),
            )
            device_id = int(cursor.lastrowid)
        return Device(device_id, normalized_name, now, now), raw_token

    def authenticate_device(self, raw_token: str) -> Device | None:
        if not raw_token:
            return None
        digest = token_hash(raw_token)
        now = int(time.time())
        with self._lock, self._connection:
            row = self._connection.execute(
                """
                SELECT id, name, created_at, last_seen_at
                FROM devices
                WHERE token_hash = ? AND revoked_at IS NULL
                """,
                (digest,),
            ).fetchone()
            if row is None:
                return None
            self._connection.execute(
                "UPDATE devices SET last_seen_at = ? WHERE id = ?",
                (now, row["id"]),
            )
        return Device(int(row["id"]), str(row["name"]), int(row["created_at"]), now)

    def list_devices(self) -> list[Device]:
        with self._lock:
            rows = self._connection.execute(
                """
                SELECT id, name, created_at, last_seen_at
                FROM devices
                WHERE revoked_at IS NULL
                ORDER BY id
                """
            ).fetchall()
        return [
            Device(
                id=int(row["id"]),
                name=str(row["name"]),
                created_at=int(row["created_at"]),
                last_seen_at=int(row["last_seen_at"]),
            )
            for row in rows
        ]

    def is_device_active(self, device_id: int) -> bool:
        with self._lock:
            row = self._connection.execute(
                "SELECT 1 FROM devices WHERE id = ? AND revoked_at IS NULL",
                (device_id,),
            ).fetchone()
        return row is not None

    def revoke_device(self, device_id: int, *, delete_private_data: bool = False) -> bool:
        with self._lock, self._connection:
            if delete_private_data:
                self._delete_private_data_locked(device_id)
            cursor = self._connection.execute(
                "UPDATE devices SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
                (int(time.time()), device_id),
            )
        return cursor.rowcount > 0

    def _delete_private_data_locked(self, device_id: int) -> None:
        table = self._connection.execute(
            """
            SELECT 1 FROM sqlite_master
            WHERE type = 'table' AND name = 'private_conversations'
            """
        ).fetchone()
        if table is not None:
            self._connection.execute(
                "DELETE FROM private_conversations WHERE device_id = ?",
                (device_id,),
            )

    def get_setting(self, key: str) -> str | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT value FROM settings WHERE key = ?", (key,)
            ).fetchone()
        return str(row["value"]) if row else None

    def set_setting(self, key: str, value: str) -> None:
        with self._lock, self._connection:
            self._connection.execute(
                """
                INSERT INTO settings(key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (key, value, int(time.time())),
            )

    def delete_setting(self, key: str) -> None:
        with self._lock, self._connection:
            self._connection.execute("DELETE FROM settings WHERE key = ?", (key,))
