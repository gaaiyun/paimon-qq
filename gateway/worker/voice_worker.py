from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import random
import ssl
import sys

import certifi
import httpx
import websockets

MAX_ASR_AUDIO_BYTES = 5_000_000


async def probe_asr(asr_url: str) -> bool:
    try:
        async with httpx.AsyncClient(timeout=3) as client:
            response = await client.get(asr_url.rstrip("/") + "/health")
            return response.status_code == 200
    except httpx.HTTPError:
        return False


async def serve(
    gateway_url: str,
    worker_token: str,
    tts_url: str,
    asr_url: str,
) -> None:
    ws_url = gateway_url.rstrip("/").replace("https://", "wss://").replace(
        "http://", "ws://"
    ) + "/api/voice-worker"
    delay = 1.0
    ssl_context = ssl.create_default_context(cafile=certifi.where())
    while True:
        try:
            async with websockets.connect(
                ws_url,
                additional_headers={"Authorization": f"Bearer {worker_token}"},
                proxy=None,
                open_timeout=20,
                max_size=20_000_000,
                ping_interval=20,
                ping_timeout=20,
                ssl=ssl_context if ws_url.startswith("wss://") else None,
            ) as socket:
                delay = 1.0
                capabilities = ["tts"]
                if await probe_asr(asr_url):
                    capabilities.append("asr")
                await socket.send(
                    json.dumps(
                        {"type": "worker.ready", "capabilities": capabilities}
                    )
                )
                print("Paimon voice worker connected.", flush=True)
                async for raw_message in socket:
                    message = json.loads(raw_message)
                    message_type = message.get("type")
                    if message_type == "tts.request":
                        await handle_request(socket, message, tts_url)
                    elif message_type == "asr.request":
                        await handle_asr_request(socket, message, asr_url)
        except (OSError, TimeoutError, websockets.WebSocketException) as exc:
            print(
                f"Voice worker reconnecting after {type(exc).__name__}.",
                file=sys.stderr,
                flush=True,
            )
            await asyncio.sleep(delay + random.random())
            delay = min(delay * 2, 30)


async def handle_request(socket, message: dict, tts_url: str) -> None:
    request_id = str(message.get("request_id") or "")
    payload = message.get("payload") or {}
    text = str(payload.get("text") or "").strip()
    voice_profile = str(payload.get("voice_profile") or "paimon").strip() or "paimon"
    try:
        async with httpx.AsyncClient(timeout=90) as client:
            response = await client.post(
                tts_url.rstrip("/") + "/tts_to_audio",
                json={
                    "text": text,
                    "length_scale": 1.0,
                    "voice_profile": voice_profile,
                },
            )
            response.raise_for_status()
        await socket.send(
            json.dumps(
                {
                    "type": "tts.result",
                    "request_id": request_id,
                    "audio_base64": base64.b64encode(response.content).decode("ascii"),
                    "content_type": response.headers.get("content-type", "audio/wav"),
                }
            )
        )
    except Exception as exc:
        await socket.send(
            json.dumps(
                {
                    "type": "tts.error",
                    "request_id": request_id,
                    "error": f"{type(exc).__name__}: local voice synthesis failed",
                }
            )
        )


async def handle_asr_request(socket, message: dict, asr_url: str) -> None:
    request_id = str(message.get("request_id") or "")
    payload = message.get("payload") or {}
    content_type = str(payload.get("content_type") or "audio/webm").split(";", 1)[0]
    duration_ms = int(payload.get("duration_ms") or 0)
    try:
        audio = base64.b64decode(str(payload.get("audio_base64") or ""), validate=True)
        if not audio or len(audio) > MAX_ASR_AUDIO_BYTES:
            raise ValueError("audio size is outside the allowed range")
        async with httpx.AsyncClient(timeout=45) as client:
            response = await client.post(
                asr_url.rstrip("/") + "/asr",
                content=audio,
                headers={
                    "Content-Type": content_type,
                    "X-Paimon-Audio-Duration-Ms": str(duration_ms),
                },
            )
            response.raise_for_status()
            result = response.json()
        await socket.send(
            json.dumps(
                {
                    "type": "asr.result",
                    "request_id": request_id,
                    "text": str(result.get("text") or "").strip(),
                    "language": str(result.get("language") or "zh"),
                    "duration_ms": int(result.get("duration_ms") or duration_ms),
                    "elapsed_ms": int(result.get("elapsed_ms") or 0),
                },
                ensure_ascii=False,
            )
        )
    except Exception as exc:
        await socket.send(
            json.dumps(
                {
                    "type": "asr.error",
                    "request_id": request_id,
                    "error": f"{type(exc).__name__}: local speech recognition failed",
                }
            )
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Paimon outbound voice worker")
    parser.add_argument(
        "--gateway",
        default=os.getenv("PAIMON_GATEWAY_URL", "http://127.0.0.1:8788"),
    )
    parser.add_argument(
        "--token",
        default=os.getenv("PAIMON_VOICE_WORKER_TOKEN", ""),
    )
    parser.add_argument(
        "--tts-url",
        default=os.getenv("PAIMON_LOCAL_TTS_URL", "http://127.0.0.1:8020"),
    )
    parser.add_argument(
        "--asr-url",
        default=os.getenv("PAIMON_LOCAL_ASR_URL", "http://127.0.0.1:8030"),
    )
    args = parser.parse_args()
    if not args.token:
        raise SystemExit("PAIMON_VOICE_WORKER_TOKEN is required")
    asyncio.run(serve(args.gateway, args.token, args.tts_url, args.asr_url))


if __name__ == "__main__":
    main()
