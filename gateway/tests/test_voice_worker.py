from __future__ import annotations

import json

from worker import voice_worker


class FakeResponse:
    content = b"RIFF-worker-test"
    headers = {"content-type": "audio/wav"}

    def raise_for_status(self) -> None:
        return None


class FakeClient:
    def __init__(self) -> None:
        self.json: dict | None = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    async def post(self, _url: str, *, json: dict):
        self.json = json
        return FakeResponse()


class FakeASRResponse:
    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return {
            "text": "你好，派蒙",
            "language": "zh",
            "duration_ms": 920,
            "elapsed_ms": 410,
        }


class FakeASRClient:
    def __init__(self) -> None:
        self.content: bytes | None = None
        self.headers: dict[str, str] | None = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    async def post(self, _url: str, *, content: bytes, headers: dict[str, str]):
        self.content = content
        self.headers = headers
        return FakeASRResponse()


class FakeSocket:
    def __init__(self) -> None:
        self.sent: dict | None = None

    async def send(self, message: str) -> None:
        self.sent = json.loads(message)


async def test_worker_forwards_voice_profile(monkeypatch) -> None:
    client = FakeClient()
    monkeypatch.setattr(voice_worker.httpx, "AsyncClient", lambda **_kwargs: client)
    socket = FakeSocket()

    await voice_worker.handle_request(
        socket,
        {
            "request_id": "request-1",
            "payload": {"text": "千晶测试", "voice_profile": "chiaki"},
        },
        "http://127.0.0.1:8020",
    )

    assert client.json == {
        "text": "千晶测试",
        "length_scale": 1.0,
        "voice_profile": "chiaki",
    }
    assert socket.sent is not None
    assert socket.sent["type"] == "tts.result"


async def test_worker_defaults_to_paimon_profile(monkeypatch) -> None:
    client = FakeClient()
    monkeypatch.setattr(voice_worker.httpx, "AsyncClient", lambda **_kwargs: client)

    await voice_worker.handle_request(
        FakeSocket(),
        {"request_id": "request-2", "payload": {"text": "派蒙测试"}},
        "http://127.0.0.1:8020",
    )

    assert client.json is not None
    assert client.json["voice_profile"] == "paimon"


async def test_worker_forwards_asr_audio_without_logging_text(monkeypatch) -> None:
    client = FakeASRClient()
    monkeypatch.setattr(voice_worker.httpx, "AsyncClient", lambda **_kwargs: client)
    socket = FakeSocket()
    audio = b"RIFF-asr-test"

    await voice_worker.handle_asr_request(
        socket,
        {
            "request_id": "asr-1",
            "payload": {
                "audio_base64": __import__("base64").b64encode(audio).decode(),
                "content_type": "audio/wav",
                "duration_ms": 1_000,
            },
        },
        "http://127.0.0.1:8030",
    )

    assert client.content == audio
    assert client.headers == {
        "Content-Type": "audio/wav",
        "X-Paimon-Audio-Duration-Ms": "1000",
    }
    assert socket.sent is not None
    assert socket.sent["type"] == "asr.result"
    assert socket.sent["text"] == "你好，派蒙"
