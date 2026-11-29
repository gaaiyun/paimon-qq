from __future__ import annotations

import asyncio
import base64
import binascii
import secrets
from dataclasses import dataclass
from typing import Any

from fastapi import WebSocket


class VoiceUnavailableError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class VoiceResult:
    audio: bytes
    content_type: str


@dataclass(frozen=True, slots=True)
class ASRResult:
    text: str
    language: str
    duration_ms: int
    elapsed_ms: int


class VoiceRelay:
    def __init__(
        self,
        *,
        timeout_seconds: int = 90,
        max_audio_bytes: int = 16_000_000,
        max_asr_audio_bytes: int = 5_000_000,
        max_asr_duration_ms: int = 30_000,
    ):
        self.timeout_seconds = timeout_seconds
        self.max_audio_bytes = max_audio_bytes
        self.max_asr_audio_bytes = max_asr_audio_bytes
        self.max_asr_duration_ms = max_asr_duration_ms
        self._worker: WebSocket | None = None
        self._worker_lock = asyncio.Lock()
        self._worker_capabilities: frozenset[str] = frozenset()
        self._pending: dict[str, asyncio.Future[VoiceResult | ASRResult]] = {}

    @property
    def connected(self) -> bool:
        return self._worker is not None

    @property
    def asr_connected(self) -> bool:
        return self.connected and "asr" in self._worker_capabilities

    async def run_worker(self, websocket: WebSocket) -> None:
        old_worker: WebSocket | None
        async with self._worker_lock:
            old_worker = self._worker
            self._worker = websocket
            self._worker_capabilities = frozenset()
        if old_worker is not None and old_worker is not websocket:
            await old_worker.close(code=4001, reason="Replaced by a newer voice worker")
        try:
            while True:
                message = await websocket.receive_json()
                await self._handle_worker_message(message)
        finally:
            async with self._worker_lock:
                if self._worker is websocket:
                    self._worker = None
                    self._worker_capabilities = frozenset()
                    self._fail_pending("派蒙语音节点已离线")

    async def synthesize(self, text: str, *, voice_profile: str = "paimon") -> VoiceResult:
        worker = self._worker
        if worker is None:
            raise VoiceUnavailableError("派蒙语音节点未在线")
        request_id = secrets.token_urlsafe(18)
        future = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        try:
            async with self._worker_lock:
                if self._worker is not worker:
                    raise VoiceUnavailableError("派蒙语音节点正在重连")
                await worker.send_json(
                    {
                        "type": "tts.request",
                        "request_id": request_id,
                        "payload": {"text": text, "voice_profile": voice_profile},
                    }
                )
            result = await asyncio.wait_for(future, timeout=self.timeout_seconds)
            if not isinstance(result, VoiceResult):
                raise VoiceUnavailableError("派蒙语音节点返回了错误的响应类型")
            return result
        except TimeoutError as exc:
            raise VoiceUnavailableError("派蒙语音生成超时") from exc
        finally:
            self._pending.pop(request_id, None)

    async def transcribe(
        self,
        audio: bytes,
        *,
        content_type: str,
        duration_ms: int,
    ) -> ASRResult:
        worker = self._worker
        if worker is None or not self.asr_connected:
            raise VoiceUnavailableError("本机语音识别节点未在线")
        if not audio or len(audio) > self.max_asr_audio_bytes:
            raise VoiceUnavailableError("录音大小不符合限制")
        if duration_ms <= 0 or duration_ms > self.max_asr_duration_ms:
            raise VoiceUnavailableError("录音时长不符合限制")

        request_id = secrets.token_urlsafe(18)
        future = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        try:
            async with self._worker_lock:
                if self._worker is not worker:
                    raise VoiceUnavailableError("本机语音识别节点正在重连")
                await worker.send_json(
                    {
                        "type": "asr.request",
                        "request_id": request_id,
                        "payload": {
                            "audio_base64": base64.b64encode(audio).decode("ascii"),
                            "content_type": content_type,
                            "duration_ms": duration_ms,
                        },
                    }
                )
            result = await asyncio.wait_for(future, timeout=self.timeout_seconds)
            if not isinstance(result, ASRResult):
                raise VoiceUnavailableError("语音识别节点返回了错误的响应类型")
            return result
        except TimeoutError as exc:
            raise VoiceUnavailableError("本机语音识别超时") from exc
        finally:
            self._pending.pop(request_id, None)

    async def _handle_worker_message(self, message: dict[str, Any]) -> None:
        message_type = str(message.get("type") or "")
        if message_type == "heartbeat":
            return
        if message_type == "worker.ready":
            capabilities = message.get("capabilities") or []
            self._worker_capabilities = frozenset(
                str(item) for item in capabilities if isinstance(item, str)
            )
            return
        request_id = str(message.get("request_id") or "")
        future = self._pending.get(request_id)
        if future is None or future.done():
            return
        if message_type in {"tts.error", "asr.error"}:
            future.set_exception(
                VoiceUnavailableError(str(message.get("error") or "本机语音服务失败"))
            )
            return
        if message_type == "asr.result":
            text = str(message.get("text") or "").strip()
            if not text:
                future.set_exception(VoiceUnavailableError("没有识别到语音"))
                return
            future.set_result(
                ASRResult(
                    text=text,
                    language=str(message.get("language") or "zh"),
                    duration_ms=int(message.get("duration_ms") or 0),
                    elapsed_ms=int(message.get("elapsed_ms") or 0),
                )
            )
            return
        if message_type != "tts.result":
            return
        encoded = str(message.get("audio_base64") or "")
        try:
            audio = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error):
            future.set_exception(VoiceUnavailableError("语音节点返回了无效音频"))
            return
        if not audio or len(audio) > self.max_audio_bytes:
            future.set_exception(VoiceUnavailableError("语音音频大小不符合限制"))
            return
        future.set_result(
            VoiceResult(
                audio=audio,
                content_type=str(message.get("content_type") or "audio/wav"),
            )
        )

    def _fail_pending(self, message: str) -> None:
        for future in self._pending.values():
            if not future.done():
                future.set_exception(VoiceUnavailableError(message))
