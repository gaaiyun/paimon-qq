from __future__ import annotations

from paimon_gateway.noiz_voice import NoizVoice
from paimon_gateway.voice_relay import ASRResult, VoiceRelay, VoiceResult, VoiceUnavailableError


class VoiceProfileNotAllowedError(VoiceUnavailableError):
    pass


class VoiceService:
    def __init__(
        self,
        *,
        cloud: NoizVoice,
        local: VoiceRelay,
        allowed_profiles: tuple[str, ...],
        cloud_first_profiles: tuple[str, ...],
    ) -> None:
        self.cloud = cloud
        self.local = local
        self.allowed_profiles = frozenset(allowed_profiles)
        self.cloud_first_profiles = frozenset(cloud_first_profiles)

    @property
    def connected(self) -> bool:
        return self.cloud.enabled or self.local.connected

    @property
    def local_connected(self) -> bool:
        return self.local.connected

    @property
    def asr_connected(self) -> bool:
        return self.local.asr_connected

    @property
    def cloud_enabled(self) -> bool:
        return self.cloud.enabled

    @property
    def cloud_used_chars(self) -> int:
        return self.cloud.used_chars

    @property
    def cloud_profiles(self) -> tuple[str, ...]:
        return self.cloud.configured_profiles

    async def run_worker(self, websocket) -> None:
        await self.local.run_worker(websocket)

    async def transcribe(
        self,
        audio: bytes,
        *,
        content_type: str,
        duration_ms: int,
    ) -> ASRResult:
        return await self.local.transcribe(
            audio,
            content_type=content_type,
            duration_ms=duration_ms,
        )

    async def synthesize(
        self,
        text: str,
        *,
        voice_profile: str = "paimon",
        prefer_local: bool = False,
    ) -> VoiceResult:
        if voice_profile not in self.allowed_profiles:
            raise VoiceProfileNotAllowedError(
                f"Voice profile is not allowed: {voice_profile}"
            )

        cloud = (
            self.cloud.enabled_for(voice_profile),
            self.cloud.synthesize,
        )
        local = (self.local.connected, self.local.synthesize)
        providers = (
            (local, cloud)
            if prefer_local
            else (cloud, local)
        )
        last_error: VoiceUnavailableError | None = None
        for (available, synthesize) in providers:
            if not available:
                continue
            try:
                return await synthesize(text, voice_profile=voice_profile)
            except VoiceUnavailableError as exc:
                last_error = exc
        if last_error is not None:
            raise last_error from None
        raise VoiceUnavailableError(f"角色语音未配置: {voice_profile}")
