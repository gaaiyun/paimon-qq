from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from paimon_gateway.config import Settings


class FakeHermesClient:
    def __init__(self) -> None:
        self.connected = False
        self.handler = None
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.live_session_id = "live-1234"
        self.durable_session_id = "stored-abcdef"
        self.history_messages: list[dict[str, Any]] = []
        self._session_sequence = 0
        self.deleted_session_ids: list[str] = []

    def set_event_handler(self, handler) -> None:
        self.handler = handler

    async def start(self) -> None:
        self.connected = True
        await self.emit("gateway.ready", {})

    async def close(self) -> None:
        self.connected = False

    async def request(self, method: str, params: dict[str, Any]) -> Any:
        self.calls.append((method, params))
        if method == "session.create":
            self._session_sequence += 1
            if self._session_sequence > 1:
                suffix = self._session_sequence
                self.live_session_id = f"live-private-{suffix}"
                self.durable_session_id = f"stored-private-{suffix}"
            return {
                "session_id": self.live_session_id,
                "stored_session_id": self.durable_session_id,
            }
        if method == "session.resume":
            return {
                "session_id": self.live_session_id,
                "resumed": params["session_id"],
            }
        if method == "session.history":
            return {"count": len(self.history_messages), "messages": self.history_messages}
        if method == "model.options":
            return {
                "providers": [{"slug": "grok", "name": "Grok", "models": ["grok-4.5"]}],
                "model": "grok-4.5",
                "provider": "grok",
            }
        if method == "config.set":
            return {"key": params["key"], "value": params["value"], "confirm_required": False}
        if method == "image.attach_bytes":
            return {"attached": True, "count": 1, "path": "/tmp/paimon-camera.jpg"}
        if method == "image.detach":
            return {"detached": True, "count": 0}
        if method == "file.attach":
            return {
                "attached": True,
                "name": params["name"],
                "ref_text": f"@file:{params['name']}",
            }
        if method == "prompt.submit":
            text = str(params["text"])
            asyncio.create_task(self._complete_turn(str(params["session_id"]), text))
            return {"status": "streaming"}
        if method == "session.interrupt":
            await self.emit("message.complete", {"text": "", "status": "interrupted"})
            return {"status": "interrupted"}
        if method == "session.close":
            return {"status": "closed"}
        if method in {"clarify.respond", "approval.respond", "secret.respond", "sudo.respond"}:
            return {"status": "ok"}
        raise AssertionError(f"Unexpected method: {method}")

    async def delete_session(self, session_id: str) -> bool:
        self.deleted_session_ids.append(session_id)
        return True

    async def emit(self, event_type: str, payload: dict[str, Any]) -> None:
        await self.emit_for_session(self.live_session_id, event_type, payload)

    async def emit_for_session(
        self, session_id: str, event_type: str, payload: dict[str, Any]
    ) -> None:
        if self.handler is None:
            return
        await self.handler(
            {
                "jsonrpc": "2.0",
                "method": "event",
                "params": {
                    "type": event_type,
                    "session_id": session_id,
                    "payload": payload,
                },
            }
        )

    async def _complete_turn(self, session_id: str, text: str) -> None:
        await asyncio.sleep(0)
        await self.emit_for_session(session_id, "message.delta", {"text": f"收到：{text}"})
        reply = f"收到：{text}"
        self.history_messages.extend(
            [
                {"role": "user", "content": text},
                {"role": "assistant", "content": reply},
            ]
        )
        await self.emit_for_session(
            session_id,
            "message.complete",
            {"text": reply, "status": "complete", "usage": {"total": 10}},
        )


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path,
        pairing_code="mvp-pairing-code",
        secure_cookies=False,
        allowed_origins=("http://testserver",),
        ticket_ttl_seconds=30,
        turn_timeout_seconds=5,
        testing=True,
    )


@pytest.fixture
def fake_hermes() -> FakeHermesClient:
    return FakeHermesClient()
