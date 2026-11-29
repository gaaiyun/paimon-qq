"""Paimon's QQ voice notes. Production uses an AF_UNIX service and Tencent SILK."""

from __future__ import annotations

import asyncio
import io
import json
import os
import subprocess
from pathlib import Path

PRESETS = {
    "greeting": "旅行者，你来啦！派蒙正等你一起出发呢。",
    "treasure": "哇，是宝箱！旅行者，快打开看看，里面有什么呀？",
    "food": "咦，好香啊！旅行者，给派蒙也留一口嘛！",
    "rest": "走累啦？那就歇一会儿吧，派蒙陪着你。",
    "cheer": "再试一次嘛！旅行者，这次派蒙帮你加油！",
    "listen": "旅行者，派蒙在听。你慢慢说。",
}
_SILK = b"\x02#!SILK_V3"
_MAX_AUDIO = 6_000_000


class VoiceUnavailable(RuntimeError):
    pass


def _codec():
    try:
        from .codec import _silk
        return _silk
    except ImportError:
        import pysilk
        return pysilk


def encode_voice(audio: bytes) -> bytes:
    if len(audio) > _MAX_AUDIO:
        raise VoiceUnavailable("语音超过文件限制")
    form = "wav" if audio[:4] == b"RIFF" else "ogg" if audio[:4] == b"OggS" else "mp3"
    decoded = subprocess.run(
        ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-protocol_whitelist", "pipe",
         "-f", form, "-i", "pipe:0", "-map", "0:a:0", "-t", "60.02", "-ac", "1", "-ar", "24000",
         "-f", "s16le", "pipe:1"],
        input=audio, capture_output=True, timeout=12,
    )
    pcm = decoded.stdout
    if decoded.returncode or not 12_000 <= len(pcm) < 60 * 48_000:
        raise VoiceUnavailable("语音解码失败或时长超出范围")
    samples = memoryview(pcm).cast("h")
    if max(samples) - min(samples) < 256:
        raise VoiceUnavailable("语音过于安静")
    encoded = io.BytesIO()
    _codec().encode(io.BytesIO(pcm), encoded, 24000, 24000, tencent=True)
    data = encoded.getvalue()
    if not data.startswith(_SILK):
        raise VoiceUnavailable("SILK 编码失败")
    return data


async def render_voice(text: str, *, preset: str | None = None) -> bytes:
    """Return a Tencent SILK voice note. A preset may accompany its exact text or an empty string."""
    text = text.strip()
    if preset is None:
        preset = next((key for key, line in PRESETS.items() if text == line), None)
    if preset is not None:
        if preset not in PRESETS or (text and text != PRESETS[preset]):
            raise ValueError("预设与台词不匹配")
        clip = Path(__file__).parent / "presets" / f"{preset}.silk"
        if clip.is_file():
            audio = clip.read_bytes()
            if not audio.startswith(_SILK):
                raise VoiceUnavailable("预设的 SILK 文件损坏")
            return audio
        text = PRESETS[preset]
    if not 1 <= len(text) <= 120:
        raise ValueError("动态台词应为 1 至 120 个字符")
    path = os.getenv("PAIMON_QQ_VOICE_SOCKET", "/opt/data/paimon-media/voice.sock")
    try:
        async with asyncio.timeout(115):
            reader, writer = await asyncio.open_unix_connection(path, limit=1024)
            try:
                writer.write(json.dumps({"text": text}, ensure_ascii=False).encode() + b"\n")
                await writer.drain()
                response = json.loads(await reader.readline())
                size = response.get("bytes", 0)
                if type(size) is not int or not 0 < size <= _MAX_AUDIO:
                    raise VoiceUnavailable("派蒙动态语音暂时不可用")
                audio = await reader.readexactly(size)
            finally:
                writer.close()
                await writer.wait_closed()
        return await asyncio.to_thread(encode_voice, audio)
    except (OSError, TimeoutError, EOFError, ValueError, subprocess.SubprocessError) as exc:
        raise VoiceUnavailable("派蒙动态语音暂时不可用") from exc
