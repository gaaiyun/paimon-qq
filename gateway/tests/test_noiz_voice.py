from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from paimon_gateway.noiz_voice import NoizVoice
from paimon_gateway.voice_relay import VoiceUnavailableError


class FakeResponse:
    status_code = 200
    content = b"RIFF\x04\x00\x00\x00WAVEcloud-test"
    headers = {"content-type": "audio/wav"}


class FakeClient:
    calls = 0
    last_request = None
    last_init = None

    def __init__(self, **kwargs) -> None:
        type(self).last_init = kwargs

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    async def post(self, *_args, **_kwargs):
        type(self).calls += 1
        type(self).last_request = _kwargs
        return FakeResponse()


async def test_noiz_voice_counts_and_caches_chars(tmp_path, monkeypatch) -> None:
    FakeClient.calls = 0
    FakeClient.last_request = None
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    voice = NoizVoice(
        api_key="test-key",
        voice_id="test-voice",
        data_dir=tmp_path,
        char_limit=20,
        timeout_seconds=2,
    )

    first = await voice.synthesize("派蒙测试")
    second = await voice.synthesize("派蒙测试")

    assert first.audio == b"RIFF\x04\x00\x00\x00WAVEcloud-test"
    assert second.audio == first.audio
    assert voice.used_chars == 4
    assert FakeClient.calls == 1
    assert FakeClient.last_request["data"] == {
        "text": "派蒙测试",
        "voice_id": "test-voice",
    }


async def test_noiz_voice_detects_cached_audio_content_type(tmp_path, monkeypatch) -> None:
    FakeClient.calls = 0
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    voice = NoizVoice(
        api_key="test-key",
        voice_id="test-voice",
        data_dir=tmp_path,
        char_limit=20,
        timeout_seconds=2,
    )

    first = await voice.synthesize("缓存测试")
    second = await voice.synthesize("缓存测试")

    assert first.content_type == "audio/wav"
    assert second.content_type == "audio/wav"
    assert FakeClient.calls == 1


@pytest.mark.parametrize(
    "text",
    [
        "派蒙会说 Hermes Agent 和 OpenAI。",
        "Hermes Agent is ready.",
    ],
)
async def test_noiz_voice_selects_language(
    tmp_path, monkeypatch, text
) -> None:
    FakeClient.calls = 0
    FakeClient.last_request = None
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    voice = NoizVoice(
        api_key="test-key",
        voice_id="test-voice",
        data_dir=tmp_path,
        char_limit=100,
        timeout_seconds=2,
    )

    await voice.synthesize(text)

    # Language remains part of the cache key but is intentionally not sent.
    # Noiz's cloned-voice example lets the provider infer it from the text.
    assert "target_lang" not in FakeClient.last_request["data"]


async def test_noiz_voice_hard_limit_blocks_request(tmp_path, monkeypatch) -> None:
    FakeClient.calls = 0
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    voice = NoizVoice(
        api_key="test-key",
        voice_id="test-voice",
        data_dir=tmp_path,
        char_limit=3,
        timeout_seconds=2,
    )

    with pytest.raises(VoiceUnavailableError, match="安全阈值"):
        await voice.synthesize("四个字符")
    assert FakeClient.calls == 0


async def test_noiz_voice_uses_authenticated_relay(tmp_path, monkeypatch) -> None:
    FakeClient.calls = 0
    FakeClient.last_request = None
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    voice = NoizVoice(
        api_key="test-key",
        voice_id="test-voice",
        data_dir=tmp_path,
        char_limit=100,
        timeout_seconds=2,
        api_base_url="https://relay.example/v1/",
        relay_token="relay-secret",
    )

    await voice.synthesize("派蒙测试代理")

    assert FakeClient.last_request["headers"] == {
        "Authorization": "test-key",
        "X-Paimon-Relay": "relay-secret",
    }


async def test_noiz_voice_uses_configured_proxy(tmp_path, monkeypatch) -> None:
    FakeClient.calls = 0
    FakeClient.last_init = None
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    voice = NoizVoice(
        api_key="test-key",
        voice_id="test-voice",
        data_dir=tmp_path,
        char_limit=100,
        timeout_seconds=2,
        proxy_url="http://proxy.example:8080",
    )

    await voice.synthesize("代理路径测试")

    assert FakeClient.last_init == {
        "timeout": 2,
        "proxy": "http://proxy.example:8080",
    }


async def test_noiz_voice_selects_voice_id_from_profile_map(tmp_path, monkeypatch) -> None:
    FakeClient.calls = 0
    FakeClient.last_request = None
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    voice = NoizVoice(
        api_key="test-key",
        voice_ids={"paimon": "paimon-voice", "chiaki": "chiaki-voice"},
        data_dir=tmp_path,
        char_limit=100,
        timeout_seconds=2,
    )

    await voice.synthesize("千晶测试", voice_profile="chiaki")

    assert FakeClient.last_request["data"]["voice_id"] == "chiaki-voice"


async def test_noiz_voice_rejects_unconfigured_profile_without_request(
    tmp_path, monkeypatch
) -> None:
    FakeClient.calls = 0
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    voice = NoizVoice(
        api_key="test-key",
        voice_ids={"paimon": "paimon-voice"},
        data_dir=tmp_path,
        char_limit=100,
        timeout_seconds=2,
    )

    with pytest.raises(VoiceUnavailableError, match="chiaki"):
        await voice.synthesize("千晶测试", voice_profile="chiaki")
    assert FakeClient.calls == 0


def test_noiz_voice_reports_configured_profiles_without_voice_ids() -> None:
    voice = NoizVoice(
        api_key="test-key",
        voice_ids={"rin-hsr": "rin-voice", "setsuna": "setsuna-voice"},
        data_dir=Path("unused"),
        char_limit=100,
        timeout_seconds=2,
    )

    assert voice.configured_profiles == ("rin-hsr", "setsuna")
