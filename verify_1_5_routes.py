"""Hermes-image integration check; run with a sibling paimon-travel candidate."""

import asyncio
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch


async def check(home):
    from gateway.config import GatewayConfig, Platform, PlatformConfig
    from gateway.platforms.base import SendResult
    from gateway.platforms.qqbot.adapter import QQAdapter
    from gateway.run import GatewayRunner
    from hermes_cli.plugins import discover_plugins, get_plugin_command_handler, invoke_hook

    discover_plugins()
    assert get_plugin_command_handler("paimon-travel")
    research = next(mod for mod in list(sys.modules.values()) if str(getattr(mod, "__file__", "")).endswith("/paimon-travel/research_tools.py"))
    owner = "qa-owner"
    config = PlatformConfig(enabled=True, extra={"allow_admin_from":["qa-admin"], "allow_from":[owner],
                            "dm_policy":"allowlist", "user_allowed_commands":["paimon-travel"]})
    platform = Platform.QQBOT
    adapter = QQAdapter(config)
    adapter.send = AsyncMock(return_value=SendResult(success=True, message_id="mock-qq-receipt"))
    adapter.send_typing = AsyncMock()
    runner = object.__new__(GatewayRunner)
    runner.adapters = {platform: adapter}
    runner.config = GatewayConfig(platforms={platform: config})
    runner.session_store, runner.pairing_store = MagicMock(), MagicMock()
    runner.pairing_store.is_approved.return_value = False
    runner.pairing_store._is_rate_limited.return_value = True
    runner._running_agents, runner._running_agents_ts, runner._pending_messages = {}, {}, {}
    runner._update_prompt_pending, runner._session_run_generation = {}, {}
    runner.hooks = SimpleNamespace(emit_collect=AsyncMock(return_value=[]), emit=AsyncMock())
    observed = []

    async def model_sink(event, *args, **kwargs):
        results = invoke_hook("pre_llm_call", platform="qqbot", sender_id=owner,
                              user_message=event.text, session_id="offline-session")
        contexts = [item["context"] for item in results if isinstance(item, dict) and "context" in item]
        observed.extend(contexts)
        return "offline generation"
    runner._handle_message_with_agent = model_sink
    adapter.set_message_handler(runner._handle_message)

    async def receive(mid, text, who=owner):
        count = adapter.send.await_count
        await adapter._on_message("C2C_MESSAGE_CREATE", {"id":mid, "content":text, "author":{"user_openid":who}})
        while adapter._background_tasks:
            await asyncio.gather(*tuple(adapter._background_tasks))
        if adapter.send.await_count > count:
            call = adapter.send.await_args
            return call.kwargs.get("content") or call.args[1]

    seen = []
    def response(_client, url, params=None, **kwargs):
        seen.append((url, params))
        if url == "https://so.toutiao.com/search":
            return b"<html></html>"
        return b"<rss><channel><item><title>QA OpenStreetMap</title><link>https://www.openstreetmap.org/</link></item></channel></rss>"
    with patch.object(research, "_get", side_effect=response):
        assert await receive("no-access", "联网搜索 OpenStreetMap", "other") is None
        result = await receive("search", "联网搜索 OpenStreetMap")
        assert result and "https://www.openstreetmap.org/" in result, result
    assert seen == [("https://so.toutiao.com/search", {"keyword":"OpenStreetMap"}),
                    ("https://www.bing.com/search", {"q":"OpenStreetMap", "format":"rss", "setmkt":"zh-CN"})], seen
    answer = await receive("code", "用 Python 算一下前 100 个偶数的平方和")
    assert answer and "1353400" in answer, answer
    assert observed == []
    print("PASS QQ owner search through Hermes rewrite with actual result formatting; natural sum through real seccomp CPython")

    assert await receive("life", "我正在准备季度汇报，先别给建议。") == "offline generation"
    assert any("暂缓解决方案" in c and "季度汇报" in c for c in observed), observed
    observed.clear()
    assert await receive("life-again", "聊聊上次说的汇报") == "offline generation"
    assert any("本人自述" in c and "正在准备季度汇报" in c for c in observed)
    print("PASS QQ normal-agent path, verified-turn hook, private real-life source and follow-up")

    # Simulate only the desktop worker's acknowledgement, in the temporary
    # bridge queue. The real plugin must create and later inspect this row.
    path = home / "paimon-workstation" / "jobs.sqlite3"
    path.parent.mkdir(mode=0o700, exist_ok=True)  # Produced by the bridge installer.
    async def fake_desktop():
        for _ in range(120):
            await asyncio.sleep(0.1)
            if not path.exists():
                continue
            with closing(sqlite3.connect(path)) as db, db:
                row = db.execute("SELECT id,kind FROM jobs WHERE status='queued'").fetchone()
                if row:
                    assert row[1] == "calculator"
                    db.execute("UPDATE jobs SET status='done',result='opened' WHERE id=?", (row[0],))
                    return
        raise AssertionError("verified QQ turn never created a desktop job")
    waiter = asyncio.create_task(fake_desktop())
    result = await receive("desktop", "在我电脑上打开计算器")
    await waiter
    assert result and "计算器" in result and "打开" in result, result
    status = await receive("desktop-status", "电脑操作状态")
    assert status and "计算器" in status, status
    print("PASS bound workstation action and status through real adapter/dispatch plus isolated desktop acknowledgement")

    private = next(mod for mod in list(sys.modules.values()) if str(getattr(mod, "__file__", "")).endswith("/paimon-travel/private_talk.py"))
    marker = "临时示例淡紫星"
    message = f"我和伴侣都是成年人，想谈亲密接触的边界。{marker}。我喜欢喝甜咖啡。"
    observed.clear()
    with patch.object(private, "_model", return_value="可以直接说想暂停。") as model:
        assert "暂停" in await receive("private-open", message)
        assert "暂停" in await receive("private-next", f"{marker}，我很担心开不了口。")
        assert model.call_count == 2
        history = model.call_args.args[0]
        assert history[0]["role"] == "user" and marker in history[0]["content"] and "亲密接触" in history[0]["content"], history
        assert "清空" in await receive("private-close", "结束私密聊天")
    assert not observed, "private exchange took the ordinary agent route"
    assert not private._recent
    memories = home / "paimon-travel" / "continuity.sqlite3"
    with closing(sqlite3.connect(memories)) as db:
        assert not db.execute("SELECT 1 FROM facts WHERE value LIKE '%甜咖啡%'").fetchone()
        assert not db.execute("SELECT 1 FROM life_notes WHERE summary LIKE ?", ("%" + marker + "%",)).fetchone()
    # A session transcript might be in the state database, a WAL or JSONL.
    # This one fresh profile contains only synthetic test turns.
    for file in home.rglob("*"):
        if file.is_file() and ("plugins" not in file.relative_to(home).parts):
            assert marker.encode() not in file.read_bytes(), f"private text persisted to {file.name}"
    print("PASS natural private topic bypasses ordinary agent, follows temporary context, clears on exit, and leaves no text in profile files, SQLite/WAL or long-term facts")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        os.environ.update(HERMES_HOME=tmp, QQ_ALLOWED_USERS="qa-owner", QQ_ALLOW_ALL_USERS="false",
                          GATEWAY_ALLOW_ALL_USERS="false", GATEWAY_ALLOWED_USERS="", HERMES_SAFE_MODE="0")
        shutil.copytree(Path(__file__).parent / "paimon-travel", home / "plugins" / "paimon-travel")
        (home / "config.yaml").write_text(json.dumps({"plugins":{"enabled":["paimon-travel"]}}))
        asyncio.run(check(home))
