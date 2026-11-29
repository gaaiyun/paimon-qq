from __future__ import annotations

import pytest

from paimon_gateway.voice_relay import VoiceResult, VoiceUnavailableError
from paimon_gateway.voice_service import VoiceService

ALLOWED_PROFILES = ("paimon", "chiaki", "setsuna", "rin-hsr", "asuka-eva2")


class FakeCloud:
    def __init__(
        self,
        *,
        enabled: bool,
        error: bool = False,
        profiles: tuple[str, ...] = ("paimon", "chiaki"),
    ) -> None:
        self.enabled = enabled
        self.error = error
        self.profiles = profiles
        self.used_chars = 0
        self.calls = 0
        self.voice_profiles: list[str] = []

    def enabled_for(self, voice_profile: str) -> bool:
        return self.enabled and voice_profile in self.profiles

    async def synthesize(
        self, _text: str, *, voice_profile: str = "paimon"
    ) -> VoiceResult:
        self.calls += 1
        self.voice_profiles.append(voice_profile)
        if self.error:
            raise VoiceUnavailableError("cloud unavailable")
        return VoiceResult(audio=b"cloud", content_type="audio/wav")


class FakeLocal:
    def __init__(self, *, connected: bool, error: bool = False) -> None:
        self.connected = connected
        self.error = error
        self.calls = 0
        self.voice_profiles: list[str] = []

    async def synthesize(self, _text: str, *, voice_profile: str = "paimon") -> VoiceResult:
        self.calls += 1
        self.voice_profiles.append(voice_profile)
        if self.error:
            raise VoiceUnavailableError("local unavailable")
        return VoiceResult(audio=b"local", content_type="audio/wav")


async def test_default_preference_uses_noiz_before_connected_local_voice() -> None:
    cloud = FakeCloud(enabled=True)
    local = FakeLocal(connected=True)
    service = VoiceService(
        cloud=cloud,
        local=local,
        allowed_profiles=ALLOWED_PROFILES,
        cloud_first_profiles=("chiaki",),
    )

    result = await service.synthesize("派蒙测试")

    assert result.audio == b"cloud"
    assert cloud.voice_profiles == ["paimon"]
    assert local.calls == 0


async def test_default_preference_falls_back_to_local_when_noiz_fails() -> None:
    cloud = FakeCloud(enabled=True, error=True)
    local = FakeLocal(connected=True)
    service = VoiceService(
        cloud=cloud,
        local=local,
        allowed_profiles=ALLOWED_PROFILES,
        cloud_first_profiles=("chiaki",),
    )

    result = await service.synthesize("派蒙测试")

    assert result.audio == b"local"
    assert cloud.calls == 1
    assert local.calls == 1


async def test_configured_profile_prefers_cloud_voice() -> None:
    cloud = FakeCloud(enabled=True, profiles=("paimon", "setsuna"))
    local = FakeLocal(connected=True)
    service = VoiceService(
        cloud=cloud,
        local=local,
        allowed_profiles=ALLOWED_PROFILES,
        cloud_first_profiles=("setsuna",),
    )

    result = await service.synthesize("刹那测试", voice_profile="setsuna")

    assert result.audio == b"cloud"
    assert cloud.voice_profiles == ["setsuna"]
    assert local.calls == 0


async def test_client_can_prefer_paired_local_voice_for_cloud_profile() -> None:
    cloud = FakeCloud(enabled=True, profiles=("chiaki",))
    local = FakeLocal(connected=True)
    service = VoiceService(
        cloud=cloud,
        local=local,
        allowed_profiles=ALLOWED_PROFILES,
        cloud_first_profiles=("chiaki",),
    )

    result = await service.synthesize(
        "千晶本地优先测试",
        voice_profile="chiaki",
        prefer_local=True,
    )

    assert result.audio == b"local"
    assert local.voice_profiles == ["chiaki"]
    assert cloud.calls == 0


async def test_local_preference_falls_back_to_noiz_when_local_fails() -> None:
    cloud = FakeCloud(enabled=True, profiles=("chiaki",))
    local = FakeLocal(connected=True, error=True)
    service = VoiceService(
        cloud=cloud,
        local=local,
        allowed_profiles=ALLOWED_PROFILES,
        cloud_first_profiles=("chiaki",),
    )

    result = await service.synthesize(
        "千晶 Noiz 回退测试",
        voice_profile="chiaki",
        prefer_local=True,
    )

    assert result.audio == b"cloud"
    assert local.voice_profiles == ["chiaki"]
    assert cloud.voice_profiles == ["chiaki"]


async def test_chiaki_falls_back_to_local_when_cloud_fails() -> None:
    cloud = FakeCloud(enabled=True)
    cloud.error = True
    local = FakeLocal(connected=True)
    service = VoiceService(
        cloud=cloud,
        local=local,
        allowed_profiles=ALLOWED_PROFILES,
        cloud_first_profiles=("chiaki",),
    )

    result = await service.synthesize("千晶测试", voice_profile="chiaki")

    assert result.audio == b"local"
    assert cloud.voice_profiles == ["chiaki"]
    assert local.voice_profiles == ["chiaki"]


async def test_chiaki_falls_back_to_local_when_cloud_profile_is_not_configured() -> None:
    cloud = FakeCloud(enabled=True, profiles=("paimon",))
    local = FakeLocal(connected=True)
    service = VoiceService(
        cloud=cloud,
        local=local,
        allowed_profiles=ALLOWED_PROFILES,
        cloud_first_profiles=("chiaki",),
    )

    result = await service.synthesize("千晶测试", voice_profile="chiaki")

    assert result.audio == b"local"
    assert cloud.calls == 0
    assert local.voice_profiles == ["chiaki"]


async def test_voice_service_rejects_profile_outside_allowlist() -> None:
    cloud = FakeCloud(enabled=True, profiles=("paimon", "untrusted"))
    local = FakeLocal(connected=True)
    service = VoiceService(
        cloud=cloud,
        local=local,
        allowed_profiles=("paimon",),
        cloud_first_profiles=("untrusted",),
    )

    with pytest.raises(VoiceUnavailableError, match="untrusted"):
        await service.synthesize("不可信请求", voice_profile="untrusted")

    assert cloud.calls == 0
    assert local.calls == 0
