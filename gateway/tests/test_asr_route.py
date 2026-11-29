from __future__ import annotations

from fastapi.testclient import TestClient

from paimon_gateway.app import create_app
from paimon_gateway.voice_relay import ASRResult


class FakeASRVoice:
    asr_connected = True

    async def transcribe(
        self,
        audio: bytes,
        *,
        content_type: str,
        duration_ms: int,
    ) -> ASRResult:
        assert audio == b"RIFF-test"
        assert content_type == "audio/wav"
        assert duration_ms == 1_000
        return ASRResult(
            text="你好，派蒙",
            language="zh",
            duration_ms=980,
            elapsed_ms=420,
        )


def _pair(client: TestClient, code: str) -> None:
    response = client.post(
        "/api/pair",
        json={"code": code, "device_name": "ASR test"},
        headers={"Origin": "http://testserver"},
    )
    assert response.status_code == 200


def _headers(duration_ms: str = "1000") -> dict[str, str]:
    return {
        "Origin": "http://testserver",
        "Content-Type": "audio/wav",
        "X-Paimon-Audio-Duration-Ms": duration_ms,
    }


def test_asr_requires_paired_device(settings, fake_hermes) -> None:
    with TestClient(create_app(settings, hermes_client=fake_hermes)) as client:
        response = client.post("/api/asr", content=b"RIFF-test", headers=_headers())
    assert response.status_code == 401


def test_asr_forwards_audio_to_local_worker(settings, fake_hermes) -> None:
    with TestClient(create_app(settings, hermes_client=fake_hermes)) as client:
        _pair(client, settings.pairing_code)
        client.app.state.paimon.voice = FakeASRVoice()
        response = client.post("/api/asr", content=b"RIFF-test", headers=_headers())
    assert response.status_code == 200
    assert response.json() == {
        "text": "你好，派蒙",
        "language": "zh",
        "duration_ms": 980,
        "elapsed_ms": 420,
        "engine": "local-whisper",
    }


def test_asr_rejects_invalid_duration(settings, fake_hermes) -> None:
    with TestClient(create_app(settings, hermes_client=fake_hermes)) as client:
        _pair(client, settings.pairing_code)
        response = client.post(
            "/api/asr",
            content=b"RIFF-test",
            headers=_headers("30001"),
        )
    assert response.status_code == 400


def test_asr_rejects_audio_larger_than_five_mb(settings, fake_hermes) -> None:
    with TestClient(create_app(settings, hermes_client=fake_hermes)) as client:
        _pair(client, settings.pairing_code)
        response = client.post(
            "/api/asr",
            content=b"x" * 5_000_001,
            headers=_headers(),
        )
    assert response.status_code == 413


def test_asr_returns_503_when_worker_has_no_asr_capability(settings, fake_hermes) -> None:
    with TestClient(create_app(settings, hermes_client=fake_hermes)) as client:
        _pair(client, settings.pairing_code)
        response = client.post("/api/asr", content=b"RIFF-test", headers=_headers())
    assert response.status_code == 503
    assert "识别节点未在线" in response.json()["detail"]
