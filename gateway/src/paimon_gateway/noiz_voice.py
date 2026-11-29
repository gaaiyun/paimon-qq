from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Mapping
from pathlib import Path

import httpx

from paimon_gateway.voice_relay import VoiceResult, VoiceUnavailableError


class NoizVoice:
    """Server-side Noiz TTS with a persistent character fuse and small disk cache."""

    # Cloned voices must use the same minimal request shape as Noiz's official
    # voice_clone.py example. Optional similarity/speed/language controls change
    # the synthesis path and caused a repeated reference-like prefix for Chiaki.
    VOICE_PROFILE_VERSION = "clone-default-v1"

    def __init__(
        self,
        *,
        api_key: str,
        voice_id: str = "",
        voice_ids: Mapping[str, str] | None = None,
        data_dir: Path,
        char_limit: int,
        timeout_seconds: int,
        api_base_url: str = "https://noiz.ai/v1",
        relay_token: str = "",
        proxy_url: str = "",
        max_audio_bytes: int = 16_000_000,
        cache_limit_bytes: int = 64_000_000,
    ) -> None:
        self.api_key = api_key
        self.voice_id = voice_id
        self.voice_ids = {
            profile_id.strip(): configured_voice_id.strip()
            for profile_id, configured_voice_id in (voice_ids or {}).items()
            if profile_id.strip() and configured_voice_id.strip()
        }
        if voice_id and "paimon" not in self.voice_ids:
            self.voice_ids["paimon"] = voice_id
        self.char_limit = max(0, char_limit)
        self.timeout_seconds = timeout_seconds
        self.api_base_url = api_base_url.rstrip("/")
        self.relay_token = relay_token
        self.proxy_url = proxy_url.strip()
        self.max_audio_bytes = max_audio_bytes
        self.cache_limit_bytes = cache_limit_bytes
        self.usage_path = data_dir / "noiz-usage.json"
        self.cache_dir = data_dir / "noiz-cache"
        self._lock = asyncio.Lock()

    @property
    def enabled(self) -> bool:
        return bool(self.api_key and self.voice_ids and self.char_limit > 0)

    @property
    def configured_profiles(self) -> tuple[str, ...]:
        if not self.api_key or self.char_limit <= 0:
            return ()
        return tuple(sorted(self.voice_ids))

    def enabled_for(self, voice_profile: str) -> bool:
        return bool(
            self.api_key
            and self.voice_ids.get(voice_profile)
            and self.char_limit > 0
        )

    @property
    def used_chars(self) -> int:
        try:
            payload = json.loads(self.usage_path.read_text(encoding="utf-8"))
            return max(0, int(payload.get("used_chars", 0)))
        except (FileNotFoundError, ValueError, TypeError, json.JSONDecodeError):
            return 0

    @staticmethod
    def _target_language(text: str) -> str:
        has_chinese = any("\u4e00" <= char <= "\u9fff" for char in text)
        has_english = any(("a" <= char.lower() <= "z") for char in text)
        if has_chinese and has_english:
            return "zh+en"
        if has_english:
            return "en"
        return "zh"

    def _cache_path(self, text: str, target_language: str, voice_id: str) -> Path:
        cache_key = (
            f"{self.VOICE_PROFILE_VERSION}\0{voice_id}\0"
            f"{target_language}\0{text}"
        )
        digest = hashlib.sha256(cache_key.encode()).hexdigest()
        return self.cache_dir / f"{digest}.wav"

    @staticmethod
    def _audio_content_type(audio: bytes) -> str:
        """Detect cached audio instead of assuming Noiz always returns WAV."""
        if len(audio) >= 12 and audio[:4] == b"RIFF" and audio[8:12] == b"WAVE":
            return "audio/wav"
        if audio.startswith(b"ID3") or (
            len(audio) >= 2 and audio[0] == 0xFF and audio[1] & 0xE0 == 0xE0
        ):
            return "audio/mpeg"
        if audio.startswith(b"OggS"):
            return "audio/ogg"
        return "application/octet-stream"

    async def synthesize(
        self, text: str, *, voice_profile: str = "paimon"
    ) -> VoiceResult:
        voice_id = self.voice_ids.get(voice_profile, "")
        if not self.enabled_for(voice_profile):
            raise VoiceUnavailableError(f"Noiz 未配置角色音色 {voice_profile}")
        normalized = text.strip()
        if not normalized:
            raise VoiceUnavailableError("没有可朗读的内容")
        target_language = self._target_language(normalized)

        async with self._lock:
            cache_path = self._cache_path(normalized, target_language, voice_id)
            try:
                cached = cache_path.read_bytes()
                if cached:
                    cache_path.touch()
                    content_type = self._audio_content_type(cached)
                    if not content_type.startswith("audio/"):
                        cache_path.unlink(missing_ok=True)
                    else:
                        return VoiceResult(audio=cached, content_type=content_type)
            except FileNotFoundError:
                pass

            used = self.used_chars
            if used + len(normalized) > self.char_limit:
                raise VoiceUnavailableError("Noiz 免费额度安全阈值已到，已切换本地语音")

            # Reserve before the external request. Failed requests remain counted locally,
            # which keeps the fuse conservative even if the provider bills the attempt.
            self.usage_path.parent.mkdir(parents=True, exist_ok=True)
            self._write_usage(used + len(normalized))

            try:
                headers = {"Authorization": self.api_key}
                if self.relay_token:
                    headers["X-Paimon-Relay"] = self.relay_token
                client_options: dict[str, object] = {
                    "timeout": self.timeout_seconds,
                }
                if self.proxy_url:
                    client_options["proxy"] = self.proxy_url
                else:
                    # Prefer IPv4 when connecting directly. The production
                    # network cannot reliably reach this relay over IPv6.
                    client_options["transport"] = httpx.AsyncHTTPTransport(
                        local_address="0.0.0.0"
                    )
                async with httpx.AsyncClient(**client_options) as client:
                    response = await client.post(
                        f"{self.api_base_url}/text-to-speech",
                        headers=headers,
                        data={
                            "text": normalized,
                            "voice_id": voice_id,
                        },
                    )
            except httpx.HTTPError as exc:
                raise VoiceUnavailableError("Noiz 云端语音暂时不可用") from exc

            if response.status_code != 200:
                raise VoiceUnavailableError(
                    f"Noiz 云端语音返回 HTTP {response.status_code}"
                )
            audio = response.content
            if not audio or len(audio) > self.max_audio_bytes:
                raise VoiceUnavailableError("Noiz 返回的音频大小不符合限制")
            content_type = response.headers.get("content-type", "audio/wav").split(";", 1)[0]
            if not content_type.startswith("audio/"):
                raise VoiceUnavailableError("Noiz 返回了非音频内容")

            self.cache_dir.mkdir(parents=True, exist_ok=True)
            cache_path.write_bytes(audio)
            self._prune_cache()
            return VoiceResult(audio=audio, content_type=content_type)

    def _write_usage(self, used_chars: int) -> None:
        temporary = self.usage_path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(
                {"used_chars": used_chars, "char_limit": self.char_limit},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        temporary.replace(self.usage_path)

    def _prune_cache(self) -> None:
        files = sorted(
            (path for path in self.cache_dir.glob("*.wav") if path.is_file()),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
        total = 0
        for path in files:
            total += path.stat().st_size
            if total > self.cache_limit_bytes:
                path.unlink(missing_ok=True)
