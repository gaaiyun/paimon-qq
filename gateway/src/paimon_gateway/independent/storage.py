from __future__ import annotations

import base64
import binascii
import json
import os
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from paimon_gateway.model_selection import current_model_selection

PRIVATE_EXPORT_VERSION = 1
PRIVATE_EXPORT_AAD = b"paimon-private-conversation-export:v1"
MAX_PRIVATE_EXPORT_PACKAGE_CHARS = 2_000_000


@dataclass(frozen=True, slots=True)
class PrivateConversation:
    id: str
    device_id: int
    title: str
    model: str
    system_prompt: str
    created_at: int
    updated_at: int


@dataclass(frozen=True, slots=True)
class PrivateMessage:
    id: str
    conversation_id: str
    role: str
    text: str
    created_at: int
    model_context: str | None = None


@dataclass(frozen=True, slots=True)
class PrivateContextSummary:
    conversation_id: str
    text: str
    created_at: int
    updated_at: int


@dataclass(frozen=True, slots=True)
class PrivateRequestLedger:
    device_id: int
    conversation_id: str
    request_id: str
    state: str
    user_message_id: str | None
    assistant_message_id: str | None
    created_at: int
    updated_at: int


@dataclass(frozen=True, slots=True)
class PrivateRequestReservation:
    ledger: PrivateRequestLedger
    user_message: PrivateMessage | None
    created: bool


class PrivateConversationExportError(ValueError):
    pass


class PrivateConversationExportTooLargeError(PrivateConversationExportError):
    pass


class PrivateConversationStore:
    def __init__(self, database_path: Path, encryption_key: str) -> None:
        database_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            key = base64.urlsafe_b64decode(encryption_key.encode("ascii"))
        except (ValueError, UnicodeEncodeError) as exc:
            raise ValueError("PAIMON_PRIVATE_DATA_KEY must be URL-safe base64") from exc
        if len(key) != 32:
            raise ValueError("PAIMON_PRIVATE_DATA_KEY must decode to exactly 32 bytes")
        self._cipher = AESGCM(key)
        self._connection = sqlite3.connect(database_path, check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._connection:
            self._connection.execute("PRAGMA foreign_keys = ON")
            self._connection.execute(
                """
                CREATE TABLE IF NOT EXISTS private_conversations (
                    id TEXT PRIMARY KEY,
                    device_id INTEGER NOT NULL,
                    title_cipher BLOB NOT NULL,
                    model TEXT NOT NULL,
                    system_prompt_cipher BLOB NOT NULL,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                )
                """
            )
            self._connection.execute(
                """
                CREATE INDEX IF NOT EXISTS private_conversations_device_updated
                ON private_conversations(device_id, updated_at DESC)
                """
            )
            self._connection.execute(
                """
                CREATE TABLE IF NOT EXISTS private_messages (
                    id TEXT PRIMARY KEY,
                    conversation_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content_cipher BLOB NOT NULL,
                    model_context_cipher BLOB,
                    created_at INTEGER NOT NULL,
                    FOREIGN KEY(conversation_id) REFERENCES private_conversations(id)
                        ON DELETE CASCADE
                )
                """
            )
            self._ensure_private_message_context_schema()
            self._connection.execute(
                """
                CREATE TABLE IF NOT EXISTS private_context_summaries (
                    conversation_id TEXT PRIMARY KEY,
                    content_cipher BLOB NOT NULL,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    FOREIGN KEY(conversation_id) REFERENCES private_conversations(id)
                        ON DELETE CASCADE
                )
                """
            )
            self._ensure_request_ledger_schema()

    def _ensure_private_message_context_schema(self) -> None:
        columns = {
            str(row["name"])
            for row in self._connection.execute(
                "PRAGMA table_info(private_messages)"
            ).fetchall()
        }
        if "model_context_cipher" not in columns:
            self._connection.execute(
                "ALTER TABLE private_messages ADD COLUMN model_context_cipher BLOB"
            )

    def _create_request_ledger_table(self) -> None:
        self._connection.execute(
            """
            CREATE TABLE private_request_results (
                device_id INTEGER NOT NULL,
                conversation_id TEXT NOT NULL,
                request_id TEXT NOT NULL,
                state TEXT NOT NULL CHECK (
                    state IN ('reserved', 'in_progress', 'completed', 'failed_or_unknown')
                ),
                user_message_id TEXT,
                assistant_message_id TEXT,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                PRIMARY KEY(device_id, conversation_id, request_id),
                UNIQUE(device_id, request_id),
                FOREIGN KEY(conversation_id) REFERENCES private_conversations(id)
                    ON DELETE CASCADE,
                FOREIGN KEY(user_message_id) REFERENCES private_messages(id)
                    ON DELETE SET NULL,
                FOREIGN KEY(assistant_message_id) REFERENCES private_messages(id)
                    ON DELETE SET NULL
            )
            """
        )

    def _ensure_request_ledger_schema(self) -> None:
        columns = {
            str(row["name"])
            for row in self._connection.execute(
                "PRAGMA table_info(private_request_results)"
            ).fetchall()
        }
        if not columns:
            self._create_request_ledger_table()
            return
        if "state" in columns:
            return

        self._connection.execute(
            "ALTER TABLE private_request_results RENAME TO private_request_results_legacy"
        )
        self._create_request_ledger_table()
        self._connection.execute(
            """
            INSERT INTO private_request_results(
                device_id, conversation_id, request_id, state,
                user_message_id, assistant_message_id, created_at, updated_at
            )
            SELECT
                legacy.device_id,
                legacy.conversation_id,
                legacy.request_id,
                'completed',
                (
                    SELECT user_message.id
                    FROM private_messages AS user_message
                    JOIN private_messages AS assistant_message
                      ON assistant_message.id = legacy.message_id
                    WHERE user_message.conversation_id = legacy.conversation_id
                      AND user_message.role = 'user'
                      AND user_message.rowid < assistant_message.rowid
                    ORDER BY user_message.rowid DESC
                    LIMIT 1
                ),
                legacy.message_id,
                legacy.created_at,
                legacy.created_at
            FROM private_request_results_legacy AS legacy
            """
        )
        self._connection.execute("DROP TABLE private_request_results_legacy")

    def _encrypt(self, value: str, *, aad: str) -> bytes:
        nonce = os.urandom(12)
        ciphertext = self._cipher.encrypt(nonce, value.encode("utf-8"), aad.encode("utf-8"))
        return nonce + ciphertext

    def _decrypt(self, value: bytes, *, aad: str) -> str:
        return self._cipher.decrypt(
            value[:12], value[12:], aad.encode("utf-8")
        ).decode("utf-8")

    def create_conversation(
        self, *, device_id: int, title: str, model: str, system_prompt: str
    ) -> PrivateConversation:
        conversation_id = str(uuid.uuid4())
        now = int(time.time())
        title_cipher = self._encrypt(title.strip() or "新私密会话", aad=conversation_id)
        prompt_cipher = self._encrypt(system_prompt, aad=conversation_id)
        with self._lock, self._connection:
            self._connection.execute(
                """
                INSERT INTO private_conversations(
                    id, device_id, title_cipher, model, system_prompt_cipher,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    conversation_id,
                    device_id,
                    title_cipher,
                    model,
                    prompt_cipher,
                    now,
                    now,
                ),
            )
        return PrivateConversation(
            conversation_id, device_id, title.strip() or "新私密会话", model,
            system_prompt, now, now
        )

    def _conversation_from_row(self, row: sqlite3.Row) -> PrivateConversation:
        conversation_id = str(row["id"])
        return PrivateConversation(
            id=conversation_id,
            device_id=int(row["device_id"]),
            title=self._decrypt(row["title_cipher"], aad=conversation_id),
            model=current_model_selection(str(row["model"])),
            system_prompt=self._decrypt(row["system_prompt_cipher"], aad=conversation_id),
            created_at=int(row["created_at"]),
            updated_at=int(row["updated_at"]),
        )

    def list_conversations(self, device_id: int) -> list[PrivateConversation]:
        with self._lock:
            rows = self._connection.execute(
                """
                SELECT * FROM private_conversations
                WHERE device_id = ? ORDER BY updated_at DESC, id DESC
                """,
                (device_id,),
            ).fetchall()
        return [self._conversation_from_row(row) for row in rows]

    def get_conversation(
        self, device_id: int, conversation_id: str
    ) -> PrivateConversation | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM private_conversations WHERE id = ? AND device_id = ?",
                (conversation_id, device_id),
            ).fetchone()
        return self._conversation_from_row(row) if row is not None else None

    def append_message(
        self, *, device_id: int, conversation_id: str, role: str, text: str
    ) -> PrivateMessage:
        if role not in {"user", "assistant", "system"}:
            raise ValueError("Unsupported private message role")
        if self.get_conversation(device_id, conversation_id) is None:
            raise ValueError("Private conversation does not exist")
        message_id = str(uuid.uuid4())
        now = int(time.time())
        content = self._encrypt(text, aad=f"{conversation_id}:{message_id}")
        with self._lock, self._connection:
            self._connection.execute(
                """
                INSERT INTO private_messages(id, conversation_id, role, content_cipher, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (message_id, conversation_id, role, content, now),
            )
            self._connection.execute(
                "UPDATE private_conversations SET updated_at = ? WHERE id = ?",
                (now, conversation_id),
            )
        return PrivateMessage(message_id, conversation_id, role, text, now)

    def set_message_model_context(
        self,
        *,
        device_id: int,
        conversation_id: str,
        message_id: str,
        model_context: str,
    ) -> bool:
        normalized_context = model_context.strip()
        if not normalized_context:
            raise ValueError("Private message model context must not be empty")
        content = self._encrypt(
            normalized_context,
            aad=f"{conversation_id}:{message_id}:model-context:v1",
        )
        with self._lock, self._connection:
            cursor = self._connection.execute(
                """
                UPDATE private_messages SET model_context_cipher = ?
                WHERE id = ? AND conversation_id = ?
                  AND EXISTS (
                      SELECT 1 FROM private_conversations
                      WHERE id = ? AND device_id = ?
                  )
                """,
                (
                    content,
                    message_id,
                    conversation_id,
                    conversation_id,
                    device_id,
                ),
            )
        return cursor.rowcount > 0

    def list_messages(self, device_id: int, conversation_id: str) -> list[PrivateMessage]:
        if self.get_conversation(device_id, conversation_id) is None:
            return []
        with self._lock:
            rows = self._connection.execute(
                """
                SELECT id, conversation_id, role, content_cipher,
                       model_context_cipher, created_at
                FROM private_messages WHERE conversation_id = ?
                ORDER BY created_at, rowid
                """,
                (conversation_id,),
            ).fetchall()
        return [
            PrivateMessage(
                id=str(row["id"]),
                conversation_id=str(row["conversation_id"]),
                role=str(row["role"]),
                text=self._decrypt(
                    row["content_cipher"],
                    aad=f"{conversation_id}:{row['id']}",
                ),
                created_at=int(row["created_at"]),
                model_context=(
                    self._decrypt(
                        row["model_context_cipher"],
                        aad=(
                            f"{conversation_id}:{row['id']}:model-context:v1"
                        ),
                    )
                    if row["model_context_cipher"] is not None
                    else None
                ),
            )
            for row in rows
        ]

    def get_context_summary(
        self, device_id: int, conversation_id: str
    ) -> PrivateContextSummary | None:
        with self._lock:
            row = self._connection.execute(
                """
                SELECT summary.conversation_id, summary.content_cipher,
                       summary.created_at, summary.updated_at
                FROM private_context_summaries AS summary
                JOIN private_conversations AS conversation
                  ON conversation.id = summary.conversation_id
                WHERE summary.conversation_id = ? AND conversation.device_id = ?
                """,
                (conversation_id, device_id),
            ).fetchone()
        if row is None:
            return None
        return PrivateContextSummary(
            conversation_id=str(row["conversation_id"]),
            text=self._decrypt(
                row["content_cipher"],
                aad=f"{conversation_id}:context-summary:v1",
            ),
            created_at=int(row["created_at"]),
            updated_at=int(row["updated_at"]),
        )

    def replace_context_with_summary(
        self,
        *,
        device_id: int,
        conversation_id: str,
        summary_text: str,
        covered_message_ids: list[str],
    ) -> PrivateContextSummary:
        normalized_summary = summary_text.strip()
        if not normalized_summary:
            raise ValueError("Private context summary must not be empty")
        unique_message_ids = list(dict.fromkeys(covered_message_ids))
        if len(unique_message_ids) != len(covered_message_ids):
            raise ValueError("Covered private message ids must be unique")
        now = int(time.time())
        content = self._encrypt(
            normalized_summary,
            aad=f"{conversation_id}:context-summary:v1",
        )
        with self._lock, self._connection:
            owner = self._connection.execute(
                """
                SELECT 1 FROM private_conversations
                WHERE id = ? AND device_id = ?
                """,
                (conversation_id, device_id),
            ).fetchone()
            if owner is None:
                raise ValueError("Private conversation does not exist")
            if unique_message_ids:
                placeholders = ",".join("?" for _ in unique_message_ids)
                matching = self._connection.execute(
                    f"""
                    SELECT COUNT(*) FROM private_messages
                    WHERE conversation_id = ? AND id IN ({placeholders})
                    """,
                    (conversation_id, *unique_message_ids),
                ).fetchone()[0]
                if matching != len(unique_message_ids):
                    raise ValueError("Covered private messages do not belong to conversation")
            existing = self._connection.execute(
                """
                SELECT created_at FROM private_context_summaries
                WHERE conversation_id = ?
                """,
                (conversation_id,),
            ).fetchone()
            created_at = int(existing["created_at"]) if existing is not None else now
            self._connection.execute(
                """
                INSERT INTO private_context_summaries(
                    conversation_id, content_cipher, created_at, updated_at
                ) VALUES (?, ?, ?, ?)
                ON CONFLICT(conversation_id) DO UPDATE SET
                    content_cipher = excluded.content_cipher,
                    updated_at = excluded.updated_at
                """,
                (conversation_id, content, created_at, now),
            )
            if unique_message_ids:
                placeholders = ",".join("?" for _ in unique_message_ids)
                self._connection.execute(
                    f"""
                    DELETE FROM private_messages
                    WHERE conversation_id = ? AND id IN ({placeholders})
                    """,
                    (conversation_id, *unique_message_ids),
                )
            self._connection.execute(
                "UPDATE private_conversations SET updated_at = ? WHERE id = ?",
                (now, conversation_id),
            )
        return PrivateContextSummary(
            conversation_id=conversation_id,
            text=normalized_summary,
            created_at=created_at,
            updated_at=now,
        )

    def delete_conversation(self, device_id: int, conversation_id: str) -> bool:
        with self._lock, self._connection:
            cursor = self._connection.execute(
                "DELETE FROM private_conversations WHERE id = ? AND device_id = ?",
                (conversation_id, device_id),
            )
        return cursor.rowcount > 0

    def rename_conversation(
        self, device_id: int, conversation_id: str, title: str
    ) -> PrivateConversation:
        normalized_title = title.strip()
        title_cipher = self._encrypt(normalized_title, aad=conversation_id)
        with self._lock, self._connection:
            cursor = self._connection.execute(
                """
                UPDATE private_conversations SET title_cipher = ?, updated_at = ?
                WHERE id = ? AND device_id = ?
                """,
                (title_cipher, int(time.time()), conversation_id, device_id),
            )
        if cursor.rowcount == 0:
            raise ValueError("Private conversation does not exist")
        conversation = self.get_conversation(device_id, conversation_id)
        if conversation is None:
            raise RuntimeError("Private conversation disappeared after rename")
        return conversation

    def delete_message(
        self, device_id: int, conversation_id: str, message_id: str
    ) -> bool:
        with self._lock, self._connection:
            cursor = self._connection.execute(
                """
                DELETE FROM private_messages
                WHERE id = ? AND conversation_id = ?
                  AND EXISTS (
                      SELECT 1 FROM private_conversations
                      WHERE id = ? AND device_id = ?
                  )
                """,
                (message_id, conversation_id, conversation_id, device_id),
            )
            if cursor.rowcount:
                self._connection.execute(
                    "UPDATE private_conversations SET updated_at = ? WHERE id = ?",
                    (int(time.time()), conversation_id),
                )
        return cursor.rowcount > 0

    def export_conversation(self, device_id: int, conversation_id: str) -> str:
        # Compaction replaces messages with a summary in one transaction.
        with self._lock:
            conversation = self.get_conversation(device_id, conversation_id)
            if conversation is None:
                raise ValueError("Private conversation does not exist")
            messages = self.list_messages(device_id, conversation_id)
            summary = self.get_context_summary(device_id, conversation_id)
        envelope = {
            "version": PRIVATE_EXPORT_VERSION,
            "conversation": {
                "title": conversation.title,
                "model": conversation.model,
                "system_prompt": conversation.system_prompt,
            },
            "messages": [
                {
                    "role": message.role,
                    "text": message.text,
                    "created_at": message.created_at,
                }
                for message in messages
            ],
        }
        if summary is not None:
            envelope["context_summary"] = summary.text
        plaintext = json.dumps(
            envelope,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        nonce = os.urandom(12)
        ciphertext = self._cipher.encrypt(nonce, plaintext, PRIVATE_EXPORT_AAD)
        export_package = base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")
        if len(export_package) > MAX_PRIVATE_EXPORT_PACKAGE_CHARS:
            raise PrivateConversationExportTooLargeError(
                "Private conversation export exceeds the "
                f"{MAX_PRIVATE_EXPORT_PACKAGE_CHARS}-character package limit"
            )
        return export_package

    def import_conversation(
        self, *, device_id: int, version: int, export_package: str
    ) -> PrivateConversation:
        conversation_data, message_data, summary = self._decode_export(version, export_package)
        conversation_id = str(uuid.uuid4())
        now = int(time.time())
        title = conversation_data["title"]
        model = current_model_selection(conversation_data["model"])
        system_prompt = conversation_data["system_prompt"]
        title_cipher = self._encrypt(title, aad=conversation_id)
        prompt_cipher = self._encrypt(system_prompt, aad=conversation_id)
        prepared_messages = []
        for item in message_data:
            message_id = str(uuid.uuid4())
            prepared_messages.append(
                (
                    message_id,
                    conversation_id,
                    item["role"],
                    self._encrypt(
                        item["text"], aad=f"{conversation_id}:{message_id}"
                    ),
                    item["created_at"],
                )
            )

        with self._lock, self._connection:
            self._connection.execute(
                """
                INSERT INTO private_conversations(
                    id, device_id, title_cipher, model, system_prompt_cipher,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    conversation_id,
                    device_id,
                    title_cipher,
                    model,
                    prompt_cipher,
                    now,
                    now,
                ),
            )
            self._connection.executemany(
                """
                INSERT INTO private_messages(
                    id, conversation_id, role, content_cipher, created_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                prepared_messages,
            )
            if summary is not None:
                self._connection.execute(
                    """
                    INSERT INTO private_context_summaries(
                        conversation_id, content_cipher, created_at, updated_at
                    ) VALUES (?, ?, ?, ?)
                    """,
                    (
                        conversation_id,
                        self._encrypt(summary, aad=f"{conversation_id}:context-summary:v1"),
                        now,
                        now,
                    ),
                )
        return PrivateConversation(
            conversation_id,
            device_id,
            title,
            model,
            system_prompt,
            now,
            now,
        )

    def _decode_export(
        self, version: int, export_package: str
    ) -> tuple[dict[str, str], list[dict[str, str | int]], str | None]:
        try:
            if version != PRIVATE_EXPORT_VERSION:
                raise PrivateConversationExportError(
                    "Private conversation export version is unsupported"
                )
            raw = base64.b64decode(
                export_package.encode("ascii"), altchars=b"-_", validate=True
            )
            if len(raw) < 29:
                raise PrivateConversationExportError(
                    "Private conversation export package is invalid"
                )
            plaintext = self._cipher.decrypt(raw[:12], raw[12:], PRIVATE_EXPORT_AAD)
            envelope = json.loads(plaintext)
            return self._validate_export_envelope(envelope)
        except (
            binascii.Error,
            InvalidTag,
            TypeError,
            UnicodeDecodeError,
            UnicodeEncodeError,
            ValueError,
        ) as exc:
            raise PrivateConversationExportError(
                "Private conversation export package is invalid"
            ) from exc

    @staticmethod
    def _validate_export_envelope(
        envelope: object,
    ) -> tuple[dict[str, str], list[dict[str, str | int]], str | None]:
        if not isinstance(envelope, dict) or envelope.get("version") != PRIVATE_EXPORT_VERSION:
            raise PrivateConversationExportError(
                "Private conversation export package is invalid"
            )
        conversation = envelope.get("conversation")
        messages = envelope.get("messages")
        if not isinstance(conversation, dict) or not isinstance(messages, list):
            raise PrivateConversationExportError(
                "Private conversation export package is invalid"
            )
        expected_conversation_fields = {"title", "model", "system_prompt"}
        if set(conversation) != expected_conversation_fields or not all(
            isinstance(conversation[field], str)
            for field in expected_conversation_fields
        ):
            raise PrivateConversationExportError(
                "Private conversation export package is invalid"
            )
        if not conversation["title"].strip() or not conversation["model"].strip():
            raise PrivateConversationExportError(
                "Private conversation export package is invalid"
            )
        validated_messages: list[dict[str, str | int]] = []
        for message in messages:
            if not isinstance(message, dict) or set(message) != {
                "role",
                "text",
                "created_at",
            }:
                raise PrivateConversationExportError(
                    "Private conversation export package is invalid"
                )
            if (
                message["role"] not in {"user", "assistant", "system"}
                or not isinstance(message["text"], str)
                or type(message["created_at"]) is not int
                or message["created_at"] < 0
            ):
                raise PrivateConversationExportError(
                    "Private conversation export package is invalid"
                )
            validated_messages.append(message)
        summary = envelope.get("context_summary")
        if summary is not None and (not isinstance(summary, str) or not summary.strip()):
            raise PrivateConversationExportError("Private conversation context summary is invalid")
        return conversation, validated_messages, summary

    def update_model(
        self, device_id: int, conversation_id: str, model: str
    ) -> PrivateConversation:
        with self._lock, self._connection:
            cursor = self._connection.execute(
                """
                UPDATE private_conversations SET model = ?, updated_at = ?
                WHERE id = ? AND device_id = ?
                """,
                (model, int(time.time()), conversation_id, device_id),
            )
        if cursor.rowcount == 0:
            raise ValueError("Private conversation does not exist")
        conversation = self.get_conversation(device_id, conversation_id)
        if conversation is None:
            raise RuntimeError("Private conversation disappeared after update")
        return conversation

    @staticmethod
    def _request_ledger_from_row(row: sqlite3.Row) -> PrivateRequestLedger:
        return PrivateRequestLedger(
            device_id=int(row["device_id"]),
            conversation_id=str(row["conversation_id"]),
            request_id=str(row["request_id"]),
            state=str(row["state"]),
            user_message_id=(
                str(row["user_message_id"])
                if row["user_message_id"] is not None
                else None
            ),
            assistant_message_id=(
                str(row["assistant_message_id"])
                if row["assistant_message_id"] is not None
                else None
            ),
            created_at=int(row["created_at"]),
            updated_at=int(row["updated_at"]),
        )

    def get_request_ledger(
        self, device_id: int, request_id: str
    ) -> PrivateRequestLedger | None:
        with self._lock:
            row = self._connection.execute(
                """
                SELECT device_id, conversation_id, request_id, state,
                       user_message_id, assistant_message_id, created_at, updated_at
                FROM private_request_results
                WHERE device_id = ? AND request_id = ?
                """,
                (device_id, request_id),
            ).fetchone()
        return self._request_ledger_from_row(row) if row is not None else None

    def reserve_request_and_append_user(
        self,
        *,
        device_id: int,
        conversation_id: str,
        request_id: str,
        text: str,
    ) -> PrivateRequestReservation:
        existing = self.get_request_ledger(device_id, request_id)
        if existing is not None:
            if existing.conversation_id != conversation_id:
                raise ValueError(
                    "request_id is already bound to a different conversation"
                )
            return PrivateRequestReservation(existing, None, False)

        message_id = str(uuid.uuid4())
        now = int(time.time())
        content = self._encrypt(text, aad=f"{conversation_id}:{message_id}")
        try:
            with self._lock, self._connection:
                conversation = self._connection.execute(
                    "SELECT 1 FROM private_conversations WHERE id = ? AND device_id = ?",
                    (conversation_id, device_id),
                ).fetchone()
                if conversation is None:
                    raise ValueError("Private conversation does not exist")
                self._connection.execute(
                    """
                    INSERT INTO private_messages(
                        id, conversation_id, role, content_cipher, created_at
                    ) VALUES (?, ?, 'user', ?, ?)
                    """,
                    (message_id, conversation_id, content, now),
                )
                self._connection.execute(
                    """
                    INSERT INTO private_request_results(
                        device_id, conversation_id, request_id, state,
                        user_message_id, assistant_message_id, created_at, updated_at
                    ) VALUES (?, ?, ?, 'reserved', ?, NULL, ?, ?)
                    """,
                    (
                        device_id,
                        conversation_id,
                        request_id,
                        message_id,
                        now,
                        now,
                    ),
                )
                self._connection.execute(
                    "UPDATE private_conversations SET updated_at = ? WHERE id = ?",
                    (now, conversation_id),
                )
        except sqlite3.IntegrityError:
            existing = self.get_request_ledger(device_id, request_id)
            if existing is None:
                raise
            if existing.conversation_id != conversation_id:
                raise ValueError(
                    "request_id is already bound to a different conversation"
                ) from None
            return PrivateRequestReservation(existing, None, False)

        ledger = PrivateRequestLedger(
            device_id=device_id,
            conversation_id=conversation_id,
            request_id=request_id,
            state="reserved",
            user_message_id=message_id,
            assistant_message_id=None,
            created_at=now,
            updated_at=now,
        )
        user_message = PrivateMessage(message_id, conversation_id, "user", text, now)
        return PrivateRequestReservation(ledger, user_message, True)

    def mark_request_in_progress(
        self, *, device_id: int, conversation_id: str, request_id: str
    ) -> None:
        with self._lock, self._connection:
            cursor = self._connection.execute(
                """
                UPDATE private_request_results
                SET state = 'in_progress', updated_at = ?
                WHERE device_id = ? AND conversation_id = ? AND request_id = ?
                  AND state = 'reserved'
                """,
                (int(time.time()), device_id, conversation_id, request_id),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("Private request could not enter in_progress state")

    def mark_request_failed_or_unknown(
        self, *, device_id: int, conversation_id: str, request_id: str
    ) -> None:
        with self._lock, self._connection:
            self._connection.execute(
                """
                UPDATE private_request_results
                SET state = 'failed_or_unknown', updated_at = ?
                WHERE device_id = ? AND conversation_id = ? AND request_id = ?
                  AND state IN ('reserved', 'in_progress')
                """,
                (int(time.time()), device_id, conversation_id, request_id),
            )

    def complete_request(
        self,
        *,
        device_id: int,
        conversation_id: str,
        request_id: str,
        text: str,
    ) -> PrivateMessage:
        message_id = str(uuid.uuid4())
        now = int(time.time())
        content = self._encrypt(text, aad=f"{conversation_id}:{message_id}")
        with self._lock, self._connection:
            self._connection.execute(
                """
                INSERT INTO private_messages(
                    id, conversation_id, role, content_cipher, created_at
                ) VALUES (?, ?, 'assistant', ?, ?)
                """,
                (message_id, conversation_id, content, now),
            )
            cursor = self._connection.execute(
                """
                UPDATE private_request_results
                SET state = 'completed', assistant_message_id = ?, updated_at = ?
                WHERE device_id = ? AND conversation_id = ? AND request_id = ?
                  AND state = 'in_progress'
                """,
                (
                    message_id,
                    now,
                    device_id,
                    conversation_id,
                    request_id,
                ),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("Private request could not be completed")
            self._connection.execute(
                "UPDATE private_conversations SET updated_at = ? WHERE id = ?",
                (now, conversation_id),
            )
        return PrivateMessage(message_id, conversation_id, "assistant", text, now)

    def get_completed_request_message(
        self, *, device_id: int, conversation_id: str, request_id: str
    ) -> PrivateMessage | None:
        with self._lock:
            row = self._connection.execute(
                """
                SELECT m.id, m.conversation_id, m.role, m.content_cipher, m.created_at
                FROM private_request_results AS request
                JOIN private_messages AS m ON m.id = request.assistant_message_id
                WHERE request.device_id = ?
                  AND request.conversation_id = ?
                  AND request.request_id = ?
                  AND request.state = 'completed'
                """,
                (device_id, conversation_id, request_id),
            ).fetchone()
        if row is None:
            return None
        return PrivateMessage(
            id=str(row["id"]),
            conversation_id=str(row["conversation_id"]),
            role=str(row["role"]),
            text=self._decrypt(
                row["content_cipher"],
                aad=f"{row['conversation_id']}:{row['id']}",
            ),
            created_at=int(row["created_at"]),
        )

    def get_request_result(
        self, device_id: int, request_id: str
    ) -> PrivateMessage | None:
        ledger = self.get_request_ledger(device_id, request_id)
        if ledger is None:
            return None
        return self.get_completed_request_message(
            device_id=device_id,
            conversation_id=ledger.conversation_id,
            request_id=request_id,
        )

    def close(self) -> None:
        self._connection.close()
