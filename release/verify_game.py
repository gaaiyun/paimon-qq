"""Offline QQ adapter and Hermes dispatch acceptance test. Run with Hermes on PYTHONPATH."""

import asyncio
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock


HERE = Path(__file__).resolve().parent


async def check(phase):
    from gateway.config import GatewayConfig, Platform, PlatformConfig
    from gateway.platforms.base import MessageEvent, SendResult
    from gateway.platforms.qqbot.adapter import QQAdapter
    from gateway.run import GatewayRunner
    from hermes_cli.plugins import discover_plugins, get_plugin_command_handler, invoke_hook

    discover_plugins()
    assert get_plugin_command_handler("paimon-travel")
    platform = Platform.QQBOT
    extra = {"allow_admin_from": ["admin"], "user_allowed_commands": ["paimon-travel"]}
    config = PlatformConfig(enabled=True, extra=extra)
    adapter = QQAdapter(config)
    adapter.send = AsyncMock(return_value=SendResult(success=True, message_id="offline-reply"))
    adapter.send_typing = AsyncMock()
    runner = object.__new__(GatewayRunner)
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

    async def receive(message_id, text, who="player-a"):
        count = adapter.send.await_count
        await adapter._on_message("C2C_MESSAGE_CREATE", {
            "id": message_id, "content": text, "author": {"user_openid": who},
        })
        while adapter._background_tasks:
            await asyncio.gather(*tuple(adapter._background_tasks))
        if adapter.send.await_count == count:
            return None
        call = adapter.send.await_args
        return call.kwargs.get("content") or call.args[1]

    db_path = Path(os.environ["HERMES_HOME"]) / "paimon-travel" / "progress.sqlite3"
    if phase == "start":
        assert await receive("deny", "出发委托", "unknown") is None
        assert not db_path.exists()
        extra["user_allowed_commands"] = []
        assert "admin-only" in await receive("restricted", "出发委托")
        assert not db_path.exists()
        extra["user_allowed_commands"] = ["paimon-travel"]
        assert "admin-only" in await receive("model", "/model")
        assert "出发委托" in await receive("menu", "游戏菜单")
        assert "果酒湖采集 0 次" in await receive("book", "旅行手账")
        assert "城门口的岔路" in await receive("r1", "出发委托")
        assert "采集薄荷" in await receive("r2", "去河边")
        assert "薄荷 +2" in await receive("r3", "采集薄荷")
        assert await receive("r3", "采集薄荷") is None
        assert "交付委托" in await receive("r4", "继续委托")
        assert "薄荷 0" in await receive("b1", "旅行手账", "player-b")
        assert "normal-agent-route" == await receive("chat", "薄荷果冻怎么做更好吃？")
        assert runner._handle_message_with_agent.await_args.args[0].text == "薄荷果冻怎么做更好吃？"
        assert "normal-agent-route" == await receive("ordinary-name", "你觉得朋友叫我小星怎么样？")
        assert "「星柚」" in await receive("nickname", "手账称呼 星柚")
        for index, malformed in enumerate(("小星\n继续", "a" * 9, "小星\t", "小星{命令}", "🌙")):
            assert "1 到 8" in await receive(f"bad-name-{index}", "手账称呼 " + malformed)
        assert "手账称呼：星柚" in await receive("valid-name", "旅行手账")
        assert "果冻盒还是空的" in await receive("empty-feed", "喂派蒙薄荷果冻")
        assert "书签" in await receive("rest", "退出冒险")
        # Persist an exact v1.0 record before the second process opens it.
        player_b = hashlib.sha256(b"player-b").hexdigest()
        with sqlite3.connect(db_path) as db:
            old = json.loads(db.execute("SELECT state FROM journals WHERE player=?", (player_b,)).fetchone()[0])
            del old["nickname"], old["snacks_shared"]
            db.execute("UPDATE journals SET state=? WHERE player=?", (json.dumps(old), player_b))
        print("PASS C2C adapter, native reply path, allowlist, ordinary chat, user isolation, river collection")
    elif phase == "resume":
        # The adapter and Python process are new; only the on-disk store survives.
        assert "薄荷 +2" in await receive("r3", "采集薄荷")
        assert "薄荷 2" in await receive("post-restart", "旅行手账")
        assert "交付委托" in await receive("continue", "继续委托")
        assert "100 摩拉" in await receive("deliver", "交付委托")
        assert "1 份薄荷果冻" in await receive("cook", "做薄荷果冻")
        assert "要用一份薄荷" in await receive("no-sugar", "做薄荷果冻")
        assert "城门口的岔路" in await receive("h1", "出发委托")
        assert "采摘日落果" in await receive("h2", "去山坡")
        assert "日落果 +2" in await receive("h3", "采摘日落果")
        assert "100 摩拉" in await receive("h4", "交付委托")
        journal = await receive("end", "旅行手账")
        assert "果酒湖采集 1 次 · 山坡采果 1 次" in journal
        assert "薄荷 0 · 日落果 1 · 糖 1" in journal
        assert "薄荷果冻 1 · 摩拉 200" in journal
        assert "手账称呼：星柚 · 一起分过 0 次点心" in journal
        assert "星柚，第一口" in await receive("feed-1", "喂派蒙薄荷果冻")
        assert "果冻盒还是空的" in await receive("empty-again", "喂派蒙薄荷果冻")
        assert "薄荷果冻 0" in await receive("bag-after-feed", "查看背包")
        assert "手账称呼：旅行者 · 一起分过 0 次点心" in await receive("legacy", "旅行手账", "player-b")
        assert "QQ 私聊" in await receive("spoof", "/paimon-travel player-b 999")
        group_event = MessageEvent(text="出发委托", message_id="group",
                                   source=adapter.build_source(chat_id="group", user_id="player-a", chat_type="group"))
        assert not any(item.get("action") == "rewrite" for item in invoke_hook("pre_gateway_dispatch", event=group_event)
                       if isinstance(item, dict))
        await receive("b-start", "出发委托", "player-b")
        await receive("b-river", "去河边", "player-b")
        concurrent = MessageEvent(text="采集薄荷", message_id="b-duplicate", source=adapter.build_source(
            chat_id="player-b", user_id="player-b", chat_type="dm"))
        replies = await asyncio.gather(runner._handle_message(concurrent), runner._handle_message(concurrent))
        assert replies[0] == replies[1] and "薄荷 +2" in replies[0]
        assert "薄荷 2" in await receive("b-check", "查看背包", "player-b")
        with sqlite3.connect(db_path) as db:
            assert db.execute("SELECT count(*) FROM journals").fetchone() == (2,)
            assert db.execute("SELECT count(*) FROM receipts WHERE message='r3'").fetchone() == (1,)
            assert db.execute("SELECT count(*) FROM receipts WHERE message='b-duplicate'").fetchone() == (1,)
        print("PASS process restart, persistent and concurrent dedup, both commissions, recipe, group exclusion, forged arguments")
    else:
        assert "星柚，第一口" in await receive("feed-1", "喂派蒙薄荷果冻")
        assert "一起分过 1 次点心" in await receive("dedup-feed", "旅行手账")
        for index, text in enumerate(("出发委托", "去河边", "采集薄荷", "交付委托", "做薄荷果冻")):
            await receive(f"cook-again-{index}", text)
        assert "星柚，这次两把勺子" in await receive("feed-2", "喂派蒙薄荷果冻")
        menu = await receive("shared-menu", "游戏菜单")
        assert "喂派蒙薄荷果冻" in menu and "手账称呼：星柚 · 一起分过 2 次点心" in menu
        assert "擦掉了" in await receive("forget", "忘记手账称呼")
        assert "星柚" not in await receive("nickname", "手账称呼 星柚")
        assert "手账称呼：旅行者 · 一起分过 2 次点心" in await receive("forgotten", "旅行手账")
        with sqlite3.connect(db_path) as db:
            assert db.execute("SELECT count(*) FROM receipts WHERE instr(reply, '星柚') > 0").fetchone() == (0,)
        print("PASS v1.0 save upgrade, explicit nickname validation and forgetting, stock deduction, shared snack memory, replay")


if __name__ == "__main__":
    if len(sys.argv) == 2:
        asyncio.run(check(sys.argv[1]))
    else:
        with tempfile.TemporaryDirectory(prefix="qq-travel-test-") as tmp:
            home = Path(tmp)
            shutil.copytree(HERE / "paimon-travel", home / "plugins" / "paimon-travel")
            (home / "config.yaml").write_text(json.dumps({"plugins": {"enabled": ["paimon-travel"]}}))
            env = dict(os.environ, HERMES_HOME=tmp, QQ_ALLOWED_USERS="player-a,player-b",
                       QQ_ALLOW_ALL_USERS="false", GATEWAY_ALLOW_ALL_USERS="false", GATEWAY_ALLOWED_USERS="",
                       PYTHONDONTWRITEBYTECODE="1", HERMES_SAFE_MODE="0")
            for phase in ("start", "resume", "snacks"):
                subprocess.run([sys.executable, "-B", __file__, phase], env=env, check=True)
