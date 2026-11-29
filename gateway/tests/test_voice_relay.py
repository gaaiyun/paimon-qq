from __future__ import annotations

import asyncio
import base64
from contextlib import suppress

import pytest

from paimon_gateway.voice_relay import VoiceRelay, VoiceUnavailableError


class FakeVoiceSocket:
    def __init__(self) -> None:
        self.incoming: asyncio.Queue[dict] = asyncio.Queue()
        self.sent: asyncio.Queue[dict] = asyncio.Queue()

    async def receive_json(self):
        return await self.incoming.get()

    async def send_json(self, message):
        await self.sent.put(message)

    async def close(self, **_kwargs):
        return None


async def test_voice_relay_returns_worker_audio() -> None:
    relay = VoiceRelay(timeout_seconds=2)
    socket = FakeVoiceSocket()
    worker_task = asyncio.create_task(relay.run_worker(socket))
    await asyncio.sleep(0)
    synthesis_task = asyncio.create_task(
        relay.synthesize("千晶测试", voice_profile="chiaki")
    )
    request = await asyncio.wait_for(socket.sent.get(), timeout=1)
    assert request["type"] == "tts.request"
    assert request["payload"] == {"text": "千晶测试", "voice_profile": "chiaki"}
    await socket.incoming.put(
        {
            "type": "tts.result",
            "request_id": request["request_id"],
            "audio_base64": base64.b64encode(b"RIFF-test").decode(),
            "content_type": "audio/wav",
        }
    )
    result = await asyncio.wait_for(synthesis_task, timeout=1)
    assert result.audio == b"RIFF-test"
    assert result.content_type == "audio/wav"
    worker_task.cancel()
    with suppress(asyncio.CancelledError):
        await worker_task


async def test_voice_relay_rejects_when_worker_is_offline() -> None:
    relay = VoiceRelay(timeout_seconds=1)
    with pytest.raises(VoiceUnavailableError, match="未在线"):
        await relay.synthesize("派蒙测试")


async def test_voice_relay_returns_worker_transcription() -> None:
    relay = VoiceRelay(timeout_seconds=2)
    socket = FakeVoiceSocket()
    worker_task = asyncio.create_task(relay.run_worker(socket))
    await asyncio.sleep(0)
    await socket.incoming.put(
        {"type": "worker.ready", "capabilities": ["tts", "asr"]}
    )
    await asyncio.sleep(0)

    transcription_task = asyncio.create_task(
        relay.transcribe(
            b"RIFF-audio",
            content_type="audio/wav",
            duration_ms=1_250,
        )
    )
    request = await asyncio.wait_for(socket.sent.get(), timeout=1)
    assert request["type"] == "asr.request"
    assert base64.b64decode(request["payload"]["audio_base64"]) == b"RIFF-audio"
    assert request["payload"]["duration_ms"] == 1_250
    await socket.incoming.put(
        {
            "type": "asr.result",
            "request_id": request["request_id"],
            "text": "你好，派蒙",
            "language": "zh",
            "duration_ms": 1_240,
            "elapsed_ms": 680,
        }
    )
    result = await asyncio.wait_for(transcription_task, timeout=1)
    assert result.text == "你好，派蒙"
    assert result.elapsed_ms == 680
    worker_task.cancel()
    with suppress(asyncio.CancelledError):
        await worker_task


async def test_voice_relay_requires_asr_capability() -> None:
    relay = VoiceRelay(timeout_seconds=1)
    socket = FakeVoiceSocket()
    worker_task = asyncio.create_task(relay.run_worker(socket))
    await asyncio.sleep(0)

    with pytest.raises(VoiceUnavailableError, match="识别节点未在线"):
        await relay.transcribe(b"audio", content_type="audio/wav", duration_ms=500)

    worker_task.cancel()
    with suppress(asyncio.CancelledError):
        await worker_task
