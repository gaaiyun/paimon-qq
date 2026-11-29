"""Send one native QQ C2C media message and retain Tencent's acknowledgement."""

import asyncio
from contextlib import closing
from hashlib import sha256
import logging
import os
from pathlib import Path
import re
from secrets import choice
import sqlite3
import tempfile
import time

from hermes_constants import get_hermes_home
from .chat_media import AUTO_MEDIA_INTERVAL, AUTO_MEDIA_SPACING
from .stickers.catalog import resolve_sticker
from .stickers.matcher import is_sticker_request, pick_sticker, sticker_followup
from .voice import PRESETS, VoiceUnavailable, render_voice


_log = logging.getLogger(__name__)
MENU = ("旅行者，想听哪一句？发「来条语音」「晚安语音」「美食语音」「宝箱语音」或「加油语音」。\n"
        "发「朗读：你的短句」，我照着念。发「用语音回答：明天去哪冒险？」，我想好再说。\n"
        "想看我吃饼干，可以说「来张派蒙的吃饼干贴图」。也可以说「找个 QQ 吃瓜表情」或「来张翻白眼的贴图」。\n"
        "发「旅行说说」翻我的小本子，「游戏菜单」接冒险委托。")
_preset_words = {"rest": ("晚安", "睡觉", "休息"), "food": ("美食", "开饭", "吃饭", "好吃"),
                 "treasure": ("宝箱", "宝藏"), "cheer": ("加油", "鼓励", "打气", "庆祝")}


def classify_media(text):
    """Explicit user actions only. Ordinary questions are handled by Grok."""
    phrase = text.strip().strip("！!？?。 ").removeprefix("/").strip()
    if phrase in {"语音菜单", "表情菜单", "陪伴玩法", "媒体菜单"}:
        return "help", MENU
    match = re.fullmatch(r"(?:派蒙[，, ]*)?(?:朗读|语音读|读给我听)[：:\s]+(.+)", text.strip(), re.S)
    if match:
        line = match[1].strip()
        return ("speech", line) if 1 <= len(line) <= 120 else ("help", "这段有点长啦。分成每段最多 120 个字发给派蒙吧。")
    stripped = re.sub(r"^(?:小?派蒙)[，,！!：:\s]*", "", phrase)
    if (re.fullmatch(r"(?:(?:请|麻烦)?(?:你)?(?:给我|帮我)?(?:来|发|说|听)(?:给我)?(?:一)?[条个段句]?)?"
                     r"(?:派蒙的?)?(?:早安|晚安|问候|开饭|美食|宝箱|宝藏|加油|鼓励|休息|打气|庆祝)?"
                     r"(?:的)?语音(?:吧|呀|呗|哦)?", stripped)):
        return "preset", next((key for key, words in _preset_words.items() if any(w in stripped for w in words)), "greeting")
    followup = sticker_followup(text)
    if followup:
        return "sticker", followup
    if is_sticker_request(text):
        _, key = pick_sticker(text)
        if key:
            return "sticker", key
        return "help", "这张我还没找到。可以换个说法，比如「找个翻白眼的表情」或「来张派蒙的挥手贴图」。"
    return None


def _db(folder):
    conn = sqlite3.connect(folder / "deliveries.sqlite3", timeout=6)
    conn.execute("CREATE TABLE IF NOT EXISTS deliveries (owner TEXT, event TEXT, kind TEXT, "
                 "status TEXT NOT NULL, stamp REAL NOT NULL, automatic INT NOT NULL, receipt TEXT, "
                 "PRIMARY KEY(owner,event,kind))")
    conn.execute("CREATE TABLE IF NOT EXISTS recent_stickers (owner TEXT, asset TEXT, stamp REAL NOT NULL, "
                 "PRIMARY KEY(owner,asset))")
    return conn


def _followup_asset(folder, owner_key, action):
    with closing(_db(folder)) as db:
        recent = [row[0] for row in db.execute("SELECT asset FROM recent_stickers WHERE owner=? "
                                               "ORDER BY stamp DESC,rowid DESC LIMIT 3", (owner_key,))]
    if action == "@previous":
        return recent[0] if recent else None
    return choice([key for key in ("q_277", "q_264", "q_20", "q_22", "q_4") if key not in recent])


def _claim(folder, key, automatic):
    now = time.time()
    with closing(_db(folder)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT status,stamp FROM deliveries WHERE owner=? AND event=? AND kind=?", key).fetchone()
        if row:
            status, stamp = row
            if status == "sent":
                return "duplicate"
            if status == "no_previous":
                return status
            if status in {"sending", "uncertain", "rejected"}:
                return "uncertain" if status == "sending" else status
            if status == "preparing" and stamp > now - 180:
                return "busy"
        if automatic and db.execute(
            "SELECT 1 FROM deliveries WHERE owner=? AND automatic=1 AND (stamp>? OR (kind=? AND stamp>?)) AND status IN "
            "('sent','sending','preparing','uncertain') LIMIT 1",
            (key[0], now - AUTO_MEDIA_SPACING, key[2], now - AUTO_MEDIA_INTERVAL[key[2]])
        ).fetchone():
            return "throttled"
        db.execute("INSERT OR REPLACE INTO deliveries VALUES (?,?,?,'preparing',?,?,NULL)",
                   (*key, now, int(automatic)))
    return now


def _set_status(folder, key, claim_stamp, status, receipt=None, *, sticker=None):
    with closing(_db(folder)) as db, db:
        # A slow upload that outlived its claim must never publish over the newer attempt.
        stamp = claim_stamp if status == "sending" else time.time()
        changed = db.execute("UPDATE deliveries SET status=?,stamp=?,receipt=? WHERE owner=? AND event=? AND kind=? "
                             "AND stamp=? AND status IN ('preparing','sending')",
                             (status, stamp, receipt, *key, claim_stamp))
        if changed.rowcount == 1 and status == "sent" and sticker:
            db.execute("INSERT OR REPLACE INTO recent_stickers(owner,asset,stamp) VALUES(?,?,?)",
                       (key[0], sticker, stamp))
        return changed.rowcount == 1


async def deliver(adapter, owner, event_id, kind, value, *, reply_to=None, automatic=False,
                  allow_voice_fallback=False, fallback_preset="listen"):
    if (not owner or owner != os.getenv("QQ_ALLOWED_USERS") or getattr(adapter, "_allow_from", []) != [owner]
            or not event_id or kind not in {"preset", "speech", "sticker", "illustration","document"}):
        raise ValueError("Unrecognized QQ media destination or action")
    folder = get_hermes_home() / "paimon-media"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    category = "document" if kind == "document" else "image" if kind in {"sticker","illustration"} else "voice"
    key = (sha256(owner.encode()).hexdigest(), sha256(event_id.encode()).hexdigest(), category)
    claim = await asyncio.to_thread(_claim, folder, key, automatic)
    if isinstance(claim, str):
        return claim
    temporary = None
    sending = False
    stage = "prepare_image"
    try:
        if kind == "document":
            stage = "prepare_document"
            data, name = value
            with tempfile.NamedTemporaryFile(dir=folder, suffix=Path(name).suffix, delete=False) as stream:
                temporary = path = Path(stream.name)
                stream.write(data)
            file_type = 4
        elif kind == "illustration":
            from .illustration import generate
            path = await asyncio.to_thread(generate, folder, owner, event_id, value)
            file_type, name = 1, "paimon-illustration.png"
        elif kind == "sticker":
            if value in ("@previous", "@different"):
                value = await asyncio.to_thread(_followup_asset, folder, key[0], value)
                if value is None:
                    await asyncio.to_thread(_set_status, folder, key, claim, "no_previous")
                    return "no_previous"
            path = await asyncio.to_thread(resolve_sticker, value, folder)
            file_type = 1
            name = path.name if value.startswith(("q_", "f_")) else "paimon-" + value + ".png"
        else:
            stage = "voice_synthesis"
            if kind == "preset":
                data = await render_voice("", preset=value)
            elif allow_voice_fallback:
                try:
                    async with asyncio.timeout(40):
                        data = await render_voice(value)
                except (TimeoutError, VoiceUnavailable):
                    _log.info("QQ dynamic voice unavailable; using character clip")
                    data = await render_voice("", preset=fallback_preset)
            else:
                data = await render_voice(value)
            stage = "write_voice"
            with tempfile.NamedTemporaryFile(dir=folder, suffix=".silk", delete=False) as stream:
                temporary = path = Path(stream.name)
                stream.write(data)
            file_type, name = 3, "paimon.silk"
        stage = "qq_upload"
        _, upload = await adapter._upload_local_file("c2c", owner, str(path), file_type, name)
        token = upload.get("file_info")
        if not token:
            raise ValueError("Tencent did not issue a file token")
        stage = "prepare_send"
        body = {"msg_type": 7, "media": {"file_info": token}, "msg_seq": adapter._next_msg_seq(reply_to or owner)}
        if reply_to:
            body["msg_id"] = reply_to
        if not await asyncio.to_thread(_set_status, folder, key, claim, "sending"):
            return "busy"
        sending = True
        stage = "qq_send"
        receipt = await adapter._api_request("POST", f"/v2/users/{owner}/messages", body)
        message_id = receipt.get("id")
        if not isinstance(message_id, str) or not message_id.strip():
            raise ValueError("Tencent did not return a message ID")
        stage = "save_receipt"
        await asyncio.to_thread(_set_status, folder, key, claim, "sent", message_id,
                                sticker=value if kind == "sticker" else None)
        return "sent"
    except Exception as exc:
        status = "uncertain" if sending else "prepare_failed"
        if sending and re.search(r"QQ Bot API error \[4\d\d\]", str(exc)):
            status = "rejected"
        await asyncio.to_thread(_set_status, folder, key, claim, status)
        _log.warning("QQ %s delivery %s stage=%s error=%s", key[2], status, stage, type(exc).__name__)
        return status
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)
