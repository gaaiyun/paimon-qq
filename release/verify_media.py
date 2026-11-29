"""Exercise actual QQ intake and command dispatch with an isolated Hermes home."""
import asyncio
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock


async def test(folder):
    from gateway.config import GatewayConfig, Platform, PlatformConfig
    from gateway.platforms.base import SendResult
    from gateway.platforms.qqbot.adapter import QQAdapter
    from gateway.run import GatewayRunner
    from hermes_cli.plugins import discover_plugins, get_plugin_command_handler

    discover_plugins()
    assert get_plugin_command_handler("paimon-travel"), "Hermes plugin discovery"
    config = PlatformConfig(enabled=True, extra={"allow_admin_from":["admin"], "allow_from":["qa-owner"],
                                                "dm_policy":"allowlist", "user_allowed_commands":["paimon-travel"]})
    adapter = QQAdapter(config)
    runner = object.__new__(GatewayRunner)
    platform = Platform.QQBOT
    runner.adapters = {platform: adapter}
    runner.config = GatewayConfig(platforms={platform: config})
    runner.session_store = MagicMock()
    runner.pairing_store = MagicMock()
    runner.pairing_store.is_approved.return_value = False
    runner.pairing_store._is_rate_limited.return_value = True
    runner._running_agents = {}
    runner._running_agents_ts = {}
    runner._pending_messages = {}
    runner._update_prompt_pending = {}
    runner._session_run_generation = {}
    runner.hooks = SimpleNamespace(emit_collect=AsyncMock(return_value=[]), emit=AsyncMock())
    runner._handle_message_with_agent = AsyncMock(return_value="normal-agent-route")
    adapter.set_message_handler(runner._handle_message)
    adapter.send = AsyncMock(return_value=SendResult(success=True, message_id="local-test-text"))
    adapter.send_typing = AsyncMock()
    uploads, sends = [], []

    async def upload(chat_type, owner, path, filetype, name):
        data = Path(path).read_bytes()
        assert (chat_type, owner) == ("c2c", "qa-owner")
        assert {1: b"\x89PNG\r\n", 3: b"\x02#!SILK_V3"}[filetype] in data[:12]
        uploads.append(filetype)
        return name, {"file_info": "local-upload-receipt"}

    async def send(method, path, body):
        assert method == "POST" and path == "/v2/users/qa-owner/messages"
        assert body["msg_id"] in {"voice", "image", "uncertain", "pinned"}
        assert body["msg_type"] == 7 and body["media"] == {"file_info": "local-upload-receipt"}
        sends.append(body["msg_id"])
        return {} if body["msg_id"] == "uncertain" else {"id": "local-test-" + body["msg_id"]}
    adapter._upload_local_file, adapter._api_request = upload, send

    async def receive(mid, text, who="qa-owner"):
        before = adapter.send.await_count
        await adapter._on_message("C2C_MESSAGE_CREATE", {"id":mid, "content":text, "author":{"user_openid":who}})
        while adapter._background_tasks:
            await asyncio.gather(*tuple(adapter._background_tasks))
        if adapter.send.await_count > before:
            call = adapter.send.await_args
            return call.kwargs.get("content") or call.args[1]
    assert await receive("outside", "来条语音", "stranger") is None
    assert "语音" in await receive("menu", "陪伴玩法")
    assert await receive("voice", "晚安语音") is None
    assert await receive("image", "表情 吃饼干") is None
    assert uploads == [3, 1] and sends == ["voice", "image"], (uploads, sends)
    assert "确认" in await receive("uncertain", "来条语音")
    adapter._seen_messages.clear()
    assert "确认" in await receive("uncertain", "来条语音")
    assert await receive("voice", "晚安语音") is None
    assert sends == ["voice", "image", "uncertain"]
    assert "120" in await receive("long", "朗读：" + "字" * 121)
    assert not list((folder / "paimon-media").glob("*.silk"))
    assert await receive("chat", "这个表情你喜欢吗？") == "normal-agent-route"
    assert await receive("spoken-chat", "用语音回答：我们今天去哪儿玩？") == "normal-agent-route"
    for index, cmd in enumerate(("出发委托", "去河边", "采集薄荷", "交付委托")):
        assert await receive(f"game{index}", cmd)
    last = await receive("journal", "今日动态")
    assert "仅此私聊" in last and "薄荷" in last, repr(last)
    assert "薄荷" in await receive("copy", "复制说说")
    assert "admin-only" in await receive("restricted", "/model")
    mod = next(value for value in list(sys.modules.values()) if str(getattr(value, "__file__", "")).endswith("/paimon-travel/companion_media.py"))
    ledger_dir, stale_key = folder / "paimon-media", ("isolated", "expired", "image")
    first = mod._claim(ledger_dir, stale_key, False)
    with sqlite3.connect(ledger_dir / "deliveries.sqlite3") as db:
        db.execute("UPDATE deliveries SET stamp=? WHERE owner=? AND event=? AND kind=?", (first - 200, *stale_key))
    current = mod._claim(ledger_dir, stale_key, False)
    assert isinstance(current, float) and current != first
    assert not mod._set_status(ledger_dir, stale_key, first, "sending")
    assert mod._set_status(ledger_dir, stale_key, current, "sending")
    print("PASS real QQ adapter and Hermes dispatch: owner gating, exact native media, durable dedup, "
          "missing acknowledgement, privacy, delegated speech, actual commission-to-journal, copy and model permissions.")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        os.environ.update(HERMES_HOME=tmp, QQ_ALLOWED_USERS="qa-owner", QQ_ALLOW_ALL_USERS="false",
                          GATEWAY_ALLOW_ALL_USERS="false", GATEWAY_ALLOWED_USERS="", HERMES_SAFE_MODE="0")
        shutil.copytree(Path(__file__).parent / "paimon-travel", folder / "plugins" / "paimon-travel")
        (folder / "config.yaml").write_text(json.dumps({"plugins":{"enabled":["paimon-travel"]}}))
        asyncio.run(test(folder))
