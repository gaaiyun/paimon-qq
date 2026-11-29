from __future__ import annotations

import hmac
from contextlib import suppress

from fastapi import APIRouter, HTTPException, Request, Response, WebSocket
from pydantic import BaseModel, Field

from paimon_gateway.routes.pairing import _require_allowed_origin, _require_device
from paimon_gateway.voice_relay import VoiceUnavailableError
from paimon_gateway.voice_service import VoiceProfileNotAllowedError

router = APIRouter()
MAX_ASR_BYTES = 5_000_000
MAX_ASR_DURATION_MS = 30_000
ALLOWED_ASR_CONTENT_TYPES = frozenset(
    {"audio/webm", "audio/mp4", "audio/wav", "audio/x-wav", "audio/mpeg", "audio/ogg"}
)


class TTSRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2_000)
    voice_profile: str = Field(
        default="paimon",
        min_length=1,
        max_length=64,
        pattern=r"^[a-z0-9][a-z0-9_-]*$",
    )
    prefer_local: bool = False


@router.post("/api/tts")
async def synthesize_voice(body: TTSRequest, request: Request) -> Response:
    _require_allowed_origin(request)
    _require_device(request)
    try:
        result = await request.app.state.paimon.voice.synthesize(
            body.text,
            voice_profile=body.voice_profile,
            prefer_local=body.prefer_local,
        )
    except VoiceProfileNotAllowedError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except VoiceUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return Response(
        content=result.audio,
        media_type=result.content_type,
        headers={"Cache-Control": "private, no-store"},
    )


@router.get("/api/asr/status")
async def asr_status(request: Request) -> dict[str, int | bool | str]:
    _require_allowed_origin(request)
    _require_device(request)
    return {
        "available": request.app.state.paimon.voice.asr_connected,
        "engine": "local-whisper",
        "max_audio_bytes": MAX_ASR_BYTES,
        "max_duration_ms": MAX_ASR_DURATION_MS,
    }


@router.post("/api/asr")
async def transcribe_voice(request: Request) -> dict[str, int | str]:
    _require_allowed_origin(request)
    _require_device(request)
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type not in ALLOWED_ASR_CONTENT_TYPES:
        raise HTTPException(status_code=415, detail="不支持的录音格式")
    try:
        duration_ms = int(request.headers.get("x-paimon-audio-duration-ms", ""))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="录音时长无效") from exc
    if duration_ms <= 0 or duration_ms > MAX_ASR_DURATION_MS:
        raise HTTPException(status_code=400, detail="录音时长必须在 30 秒以内")
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > MAX_ASR_BYTES:
                raise HTTPException(status_code=413, detail="录音不能超过 5 MB")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="录音大小无效") from exc
    audio = await request.body()
    if not audio:
        raise HTTPException(status_code=400, detail="录音为空")
    if len(audio) > MAX_ASR_BYTES:
        raise HTTPException(status_code=413, detail="录音不能超过 5 MB")
    try:
        result = await request.app.state.paimon.voice.transcribe(
            audio,
            content_type=content_type,
            duration_ms=duration_ms,
        )
    except VoiceUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {
        "text": result.text,
        "language": result.language,
        "duration_ms": result.duration_ms,
        "elapsed_ms": result.elapsed_ms,
        "engine": "local-whisper",
    }


@router.websocket("/api/voice-worker")
async def voice_worker(websocket: WebSocket) -> None:
    state = websocket.app.state.paimon
    expected = state.settings.voice_worker_token
    presented = websocket.headers.get("authorization", "")
    expected_header = f"Bearer {expected}" if expected else ""
    if not expected_header or not hmac.compare_digest(presented, expected_header):
        await websocket.close(code=4401)
        return
    await websocket.accept()
    with suppress(Exception):
        await state.voice.run_worker(websocket)
