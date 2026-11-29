"""Only the Paimon TTS route of the local gateway is exposed through this Unix socket."""

import asyncio
import hashlib
import json
import os
import socket
import sqlite3
import stat
import struct
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx


async def main():
    provider_file = Path("/run/paimon/voice-provider.json")
    cloud = None
    device = None
    if provider_file.is_file():
        from paimon_gateway.noiz_voice import NoizVoice
        cloud = NoizVoice(data_dir=Path("/state/provider"), **json.loads(provider_file.read_text()))
    else:
        device = json.loads(Path("/run/paimon/device.json").read_text())
    budget = int(os.getenv("QQ_VOICE_DAILY_CHARS", "2000"))
    if budget < 0:
        raise ValueError("QQ_VOICE_DAILY_CHARS must be nonnegative")
    db = sqlite3.connect("/state/qq-voice.sqlite")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS usage (day TEXT PRIMARY KEY, chars INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, audio BLOB NOT NULL, touched REAL NOT NULL);
    """)
    client = httpx.AsyncClient(trust_env=False, follow_redirects=False,
                               timeout=httpx.Timeout(105, connect=3))
    socket_path = Path("/ipc/voice.sock")
    op = asyncio.Lock()

    async def synthesize(text):
        key = hashlib.sha256(text.encode()).hexdigest()
        with db:
            hit = db.execute("SELECT audio FROM cache WHERE key=?", (key,)).fetchone()
            if hit:
                db.execute("UPDATE cache SET touched=? WHERE key=?", (time.time(), key))
                return hit[0]
            day = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
            row = db.execute("SELECT chars FROM usage WHERE day=?", (day,)).fetchone()
            if (row[0] if row else 0) + len(text) > budget:
                raise ValueError("daily limit")
            db.execute("INSERT INTO usage VALUES (?,?) ON CONFLICT(day) DO UPDATE SET chars=chars+excluded.chars",
                       (day, len(text)))
        # Reserve before the request because a disconnected client or upstream
        # timeout can still consume characters on the shared provider account.
        if cloud is not None:
            speech = await cloud.synthesize(text, voice_profile="paimon")
            audio, content_type = speech.audio, speech.content_type
        else:
            response = await client.post("http://127.0.0.1:8788/api/tts",
                json={"text": text, "voice_profile": "paimon", "prefer_local": False},
                headers={"Cookie": f"paimon_device={device['token']}"})
            response.raise_for_status()
            audio, content_type = response.content, response.headers.get("content-type", "")
        if not content_type.startswith("audio/") or not 0 < len(audio) <= 6_000_000:
            raise ValueError("bad synthesis")
        with db:
            db.execute("INSERT OR REPLACE INTO cache VALUES (?,?,?)", (key, audio, time.time()))
            # Keep no more than 12 MB of audio; touching a cache hit moves it forward.
            sizes = db.execute("SELECT key,length(audio) FROM cache ORDER BY touched DESC").fetchall()
            total = 0
            for stale_key, size in sizes:
                total += size
                if total > 12_000_000:
                    db.execute("DELETE FROM cache WHERE key=?", (stale_key,))
        return audio

    async def handle(reader, writer):
        try:
            peer = writer.get_extra_info("socket")
            _, uid, _ = struct.unpack("3i", peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if uid != 10000:
                raise ValueError("invalid peer")
            request = json.loads(await asyncio.wait_for(reader.readline(), timeout=3))
            if not isinstance(request, dict) or set(request) != {"text"}:
                raise ValueError("invalid request")
            text = request["text"]
            if not isinstance(text, str) or not 1 <= len(text.strip()) <= 120:
                raise ValueError("invalid text")
            if op.locked():
                raise ValueError("service busy")
            async with op:
                audio = await asyncio.wait_for(synthesize(text.strip()), 110)
            writer.write(json.dumps({"bytes": len(audio)}).encode() + b"\n" + audio)
            await asyncio.wait_for(writer.drain(), 4)
        except Exception as exc:
            print(f"voice request unavailable ({type(exc).__name__})", flush=True)
            if not writer.is_closing():
                writer.write(b'{"bytes":0}\n')
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass

    os.umask(0o077)
    if socket_path.exists():
        if not stat.S_ISSOCK(socket_path.lstat().st_mode):
            raise RuntimeError("IPC path already exists as a non-socket")
        # Exclusive container name prevents two production peers from owning the socket.
        socket_path.unlink()
    server = await asyncio.start_unix_server(handle, path=socket_path, limit=1024, backlog=4)
    print("Paimon voice ready on private Unix socket", flush=True)
    try:
        async with server:
            await server.serve_forever()
    finally:
        await client.aclose()
        db.close()


if __name__ == "__main__":
    asyncio.run(main())
