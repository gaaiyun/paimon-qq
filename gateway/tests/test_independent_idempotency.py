from __future__ import annotations

import asyncio
import base64
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from paimon_gateway.independent.service import IndependentChatService
from paimon_gateway.independent.storage import PrivateConversationStore
from paimon_gateway.protocol import ClientFrame
from paimon_gateway.routes.websocket import _dispatch_client_frame


def encryption_key() -> str:
    return base64.urlsafe_b64encode(b"i" * 32).decode("ascii")


class BlockingProvider:
    def __init__(self) -> None:
        self.calls = 0
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def list_models(self) -> set[str]:
        return {"grok-4.5"}

    async def complete(self, *, model: str, messages: list[dict], max_tokens: int) -> str:
        self.calls += 1
        self.started.set()
        await self.release.wait()
        return "只应生成一次"


class RecordingProvider:
    def __init__(self, *, fail_first: bool = False) -> None:
        self.calls = 0
        self.fail_first = fail_first

    async def list_models(self) -> set[str]:
        return {"grok-4.5"}

    async def complete(self, *, model: str, messages: list[dict], max_tokens: int) -> str:
        self.calls += 1
        if self.fail_first and self.calls == 1:
            raise RuntimeError("provider failed after accepting the request")
        return "provider reply"


class SequencedBlockingProvider:
    def __init__(self) -> None:
        self.calls = 0
        self.first_started = asyncio.Event()
        self.second_started = asyncio.Event()
        self.release_first = asyncio.Event()

    async def list_models(self) -> set[str]:
        return {"grok-4.5"}

    async def complete(self, *, model: str, messages: list[dict], max_tokens: int) -> str:
        self.calls += 1
        if self.calls == 1:
            self.first_started.set()
            await self.release_first.wait()
        else:
            self.second_started.set()
        return f"provider reply {self.calls}"


def make_service(
    database: Path,
    provider: BlockingProvider | RecordingProvider | SequencedBlockingProvider,
) -> tuple[PrivateConversationStore, IndependentChatService]:
    store = PrivateConversationStore(database, encryption_key())
    return store, IndependentChatService(
        store=store,
        provider=provider,
        allowed_models=("grok-4.5",),
        default_model="grok-4.5",
        output_token_limit=8_000,
    )


@pytest.mark.asyncio
async def test_concurrent_duplicate_submits_call_provider_once_and_persist_one_turn(
    tmp_path: Path,
) -> None:
    provider = BlockingProvider()
    store, service = make_service(tmp_path / "private.sqlite", provider)
    try:
        conversation = service.create_conversation(device_id=1)
        arguments = {
            "device_id": 1,
            "conversation_id": conversation.id,
            "text": "并发重复请求",
            "request_id": "same-request",
        }
        first_task = asyncio.create_task(service.submit_prompt(**arguments))
        await provider.started.wait()
        second_task = asyncio.create_task(service.submit_prompt(**arguments))
        for _ in range(10):
            await asyncio.sleep(0)
        provider.release.set()
        first, second = await asyncio.gather(first_task, second_task)

        assert second == first
        assert provider.calls == 1
        assert [message.role for message in service.list_messages(1, conversation.id)] == [
            "user",
            "assistant",
        ]
    finally:
        store.close()


@pytest.mark.asyncio
async def test_different_requests_in_one_conversation_are_serialized(
    tmp_path: Path,
) -> None:
    provider = SequencedBlockingProvider()
    store, service = make_service(tmp_path / "private.sqlite", provider)
    try:
        conversation = service.create_conversation(device_id=11)
        first = asyncio.create_task(
            service.submit_prompt(
                device_id=11,
                conversation_id=conversation.id,
                text="first",
                request_id="first-request",
            )
        )
        await provider.first_started.wait()
        second = asyncio.create_task(
            service.submit_prompt(
                device_id=11,
                conversation_id=conversation.id,
                text="second",
                request_id="second-request",
            )
        )
        for _ in range(10):
            await asyncio.sleep(0)

        assert provider.calls == 1
        assert not provider.second_started.is_set()

        provider.release_first.set()
        await asyncio.gather(first, second)
        assert provider.calls == 2
        assert provider.second_started.is_set()
        assert [message.text for message in service.list_messages(11, conversation.id)] == [
            "first",
            "provider reply 1",
            "second",
            "provider reply 2",
        ]
    finally:
        store.close()


@pytest.mark.asyncio
async def test_independent_start_exposes_persisted_user_id_and_enforces_text_limit(
    tmp_path: Path,
) -> None:
    provider = RecordingProvider()
    store, service = make_service(tmp_path / "private.sqlite", provider)
    try:
        conversation = service.create_conversation(device_id=12)
        events: list[dict] = []

        async def sink(event: dict) -> None:
            events.append(event)

        state = SimpleNamespace(
            independent=service,
            settings=SimpleNamespace(max_message_chars=12),
        )
        await _dispatch_client_frame(
            state,
            ClientFrame(
                type="independent.prompt.submit",
                request_id="start-with-user-id",
                payload={"conversation_id": conversation.id, "text": "hello"},
            ),
            device_id=12,
            sink=sink,
        )
        assert events[0]["type"] == "independent.message.start"
        assert events[0]["payload"]["user_id"]
        assert events[1]["type"] == "independent.message.complete"

        with pytest.raises(ValueError, match="too long"):
            await _dispatch_client_frame(
                state,
                ClientFrame(
                    type="independent.prompt.submit",
                    request_id="oversized-independent-prompt",
                    payload={"conversation_id": conversation.id, "text": "x" * 13},
                ),
                device_id=12,
                sink=sink,
            )
        assert provider.calls == 1
    finally:
        store.close()


@pytest.mark.asyncio
async def test_request_id_reuse_in_another_conversation_is_rejected(
    tmp_path: Path,
) -> None:
    provider = RecordingProvider()
    store, service = make_service(tmp_path / "private.sqlite", provider)
    try:
        first_conversation = service.create_conversation(device_id=2, title="first")
        second_conversation = service.create_conversation(device_id=2, title="second")
        await service.submit_prompt(
            device_id=2,
            conversation_id=first_conversation.id,
            text="first prompt",
            request_id="conversation-bound-request",
        )

        with pytest.raises(ValueError, match="different conversation"):
            await service.submit_prompt(
                device_id=2,
                conversation_id=second_conversation.id,
                text="must not replay first conversation",
                request_id="conversation-bound-request",
            )

        assert provider.calls == 1
        assert service.list_messages(2, second_conversation.id) == []
    finally:
        store.close()


@pytest.mark.asyncio
async def test_provider_failure_is_fail_closed_without_duplicate_user_messages(
    tmp_path: Path,
) -> None:
    provider = RecordingProvider(fail_first=True)
    store, service = make_service(tmp_path / "private.sqlite", provider)
    try:
        conversation = service.create_conversation(device_id=3)
        arguments = {
            "device_id": 3,
            "conversation_id": conversation.id,
            "text": "provider may have accepted this",
            "request_id": "failed-request",
        }
        with pytest.raises(RuntimeError, match="provider failed"):
            await service.submit_prompt(**arguments)

        with pytest.raises(ValueError, match="cannot be retried"):
            await service.submit_prompt(**arguments)

        assert provider.calls == 1
        messages = service.list_messages(3, conversation.id)
        assert [(message.role, message.text) for message in messages] == [
            ("user", "provider may have accepted this")
        ]
    finally:
        store.close()


@pytest.mark.asyncio
async def test_restart_after_interrupted_in_progress_request_never_resubmits(
    tmp_path: Path,
) -> None:
    database = tmp_path / "private.sqlite"
    first_provider = BlockingProvider()
    store, service = make_service(database, first_provider)
    conversation = service.create_conversation(device_id=4)
    arguments = {
        "device_id": 4,
        "conversation_id": conversation.id,
        "text": "upstream outcome is unknown",
        "request_id": "interrupted-request",
    }
    task = asyncio.create_task(service.submit_prompt(**arguments))
    await first_provider.started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    store.close()

    retry_provider = RecordingProvider()
    reopened, reopened_service = make_service(database, retry_provider)
    try:
        with pytest.raises(ValueError, match="cannot be retried"):
            await reopened_service.submit_prompt(**arguments)
        assert retry_provider.calls == 0
        assert [
            message.role
            for message in reopened_service.list_messages(4, conversation.id)
        ] == ["user"]
        with sqlite3.connect(database) as connection:
            state = connection.execute(
                """
                SELECT state FROM private_request_results
                WHERE device_id = ? AND conversation_id = ? AND request_id = ?
                """,
                (4, conversation.id, "interrupted-request"),
            ).fetchone()[0]
        assert state in {"in_progress", "failed_or_unknown"}
    finally:
        reopened.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("frame_type", "request_id", "payload"),
    [
        (
            "independent.prompt.submit",
            None,
            {"text": "prompt"},
        ),
        (
            "independent.vision.submit",
            "",
            {"text": "vision", "image_data_url": "data:image/png;base64,eA=="},
        ),
        (
            "independent.file.submit",
            "   ",
            {
                "text": "file",
                "filename": "notes.txt",
                "file_data_url": "data:text/plain;base64,eA==",
            },
        ),
    ],
)
async def test_independent_submit_requires_nonempty_request_id(
    tmp_path: Path,
    frame_type: str,
    request_id: str | None,
    payload: dict[str, str],
) -> None:
    provider = RecordingProvider()
    store, service = make_service(tmp_path / f"{frame_type}.sqlite", provider)
    try:
        conversation = service.create_conversation(device_id=5)
        payload["conversation_id"] = conversation.id
        events: list[dict] = []

        async def sink(event: dict) -> None:
            events.append(event)

        with pytest.raises(ValueError, match="request_id"):
            await _dispatch_client_frame(
                SimpleNamespace(independent=service),
                ClientFrame(type=frame_type, request_id=request_id, payload=payload),
                device_id=5,
                sink=sink,
            )

        assert provider.calls == 0
        assert events == []
        assert service.list_messages(5, conversation.id) == []
    finally:
        store.close()


@pytest.mark.asyncio
async def test_legacy_completed_request_result_migrates_and_still_replays(
    tmp_path: Path,
) -> None:
    database = tmp_path / "private.sqlite"
    provider = RecordingProvider()
    store, service = make_service(database, provider)
    conversation = service.create_conversation(device_id=6)
    user = store.append_message(
        device_id=6,
        conversation_id=conversation.id,
        role="user",
        text="legacy prompt",
    )
    assistant = store.append_message(
        device_id=6,
        conversation_id=conversation.id,
        role="assistant",
        text="legacy reply",
    )
    store.close()

    with sqlite3.connect(database) as connection:
        connection.execute("DROP TABLE private_request_results")
        connection.execute(
            """
            CREATE TABLE private_request_results (
                device_id INTEGER NOT NULL,
                request_id TEXT NOT NULL,
                conversation_id TEXT NOT NULL,
                message_id TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                PRIMARY KEY(device_id, request_id),
                FOREIGN KEY(conversation_id) REFERENCES private_conversations(id)
                    ON DELETE CASCADE,
                FOREIGN KEY(message_id) REFERENCES private_messages(id)
                    ON DELETE CASCADE
            )
            """
        )
        connection.execute(
            """
            INSERT INTO private_request_results(
                device_id, request_id, conversation_id, message_id, created_at
            ) VALUES (?, ?, ?, ?, 1)
            """,
            (6, "legacy-request", conversation.id, assistant.id),
        )

    reopened, reopened_service = make_service(database, provider)
    try:
        replay = await reopened_service.submit_prompt(
            device_id=6,
            conversation_id=conversation.id,
            text="different retry text",
            request_id="legacy-request",
        )
        assert replay.message_id == assistant.id
        assert replay.text == "legacy reply"
        assert provider.calls == 0
        assert [message.id for message in reopened_service.list_messages(6, conversation.id)] == [
            user.id,
            assistant.id,
        ]
        with sqlite3.connect(database) as connection:
            row = connection.execute(
                """
                SELECT state, user_message_id, assistant_message_id
                FROM private_request_results
                WHERE device_id = ? AND conversation_id = ? AND request_id = ?
                """,
                (6, conversation.id, "legacy-request"),
            ).fetchone()
        assert row == ("completed", user.id, assistant.id)
    finally:
        reopened.close()
