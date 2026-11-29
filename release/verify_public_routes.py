"""Run genuine QQ parsing, Hermes routing, Grok decisions and public lookups with a recording outbox."""
import asyncio
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock


async def verify():
    from gateway.config import GatewayConfig, Platform, PlatformConfig
    from gateway.platforms.base import SendResult
    from gateway.platforms.qqbot.adapter import QQAdapter
    from gateway.run import GatewayRunner
    from hermes_cli.plugins import discover_plugins, invoke_hook
    from hermes_cli.runtime_provider import resolve_runtime_provider
    from model_tools import get_tool_definitions, handle_function_call
    from openai import OpenAI

    discover_plugins()
    schemas = get_tool_definitions(enabled_toolsets=["paimon_public"], quiet_mode=True)
    names = sorted(s["function"]["name"] for s in schemas)
    assert names == ["paimon_attachment","paimon_calculate","paimon_export_research","paimon_local_document","paimon_market_quotes",
                     "paimon_memory","paimon_outing","paimon_read_page","paimon_weather","paimon_web_search"], names
    owner = "qa-owner"
    config = PlatformConfig(enabled=True, extra={"allow_admin_from":["qa-admin"], "allow_from":[owner],
                            "dm_policy":"allowlist", "user_allowed_commands":["paimon-travel"]})
    adapter = QQAdapter(config)
    adapter.send = AsyncMock(return_value=SendResult(success=True, message_id="recording-only"))
    adapter.send_typing = AsyncMock()
    forbidden = AsyncMock(side_effect=AssertionError("outbound QQ transport disabled during test"))
    adapter._api_request = adapter._upload_local_file = adapter._send_c2c_text = forbidden
    runner = object.__new__(GatewayRunner)
    runner.adapters = {Platform.QQBOT: adapter}
    runner.config = GatewayConfig(platforms={Platform.QQBOT: config})
    runner.session_store, runner.pairing_store = MagicMock(), MagicMock()
    runner.pairing_store.is_approved.return_value = False
    runner.pairing_store._is_rate_limited.return_value = True
    runner._running_agents, runner._running_agents_ts, runner._pending_messages = {}, {}, {}
    runner._update_prompt_pending, runner._session_run_generation = {}, {}
    runner.hooks = SimpleNamespace(emit_collect=AsyncMock(return_value=[]), emit=AsyncMock())

    def decide(text):
        cfg = resolve_runtime_provider()
        with OpenAI(base_url=cfg["base_url"], api_key=cfg["api_key"], timeout=35, max_retries=0) as client:
            result = client.chat.completions.create(model="grok-4.7", tools=schemas, tool_choice="auto", max_tokens=280,
                    messages=[{"role":"system","content":"你是派蒙，遇到要求实际查询或计算的问题应使用可用工具。参数按工具说明填写。"},
                              {"role":"user","content":text}])
        call = result.choices[0].message.tool_calls[0].function
        value = json.loads(handle_function_call(call.name, json.loads(call.arguments)))
        print("NATIVE", result.model, call.name, value["status"], flush=True)
        assert call.name == "paimon_calculate" and value["status"] == "ok", value
        return value["text"]

    async def with_model(event, *args, **kwargs):
        invoke_hook("pre_llm_call", platform="qqbot", sender_id=owner, user_message=event.text, session_id="qa-live")
        return await asyncio.to_thread(decide, event.text)

    runner._handle_message_with_agent = with_model
    adapter.set_message_handler(runner._handle_message)
    async def receive(mid, text):
        before = adapter.send.await_count
        await adapter._on_message("C2C_MESSAGE_CREATE", {"id":mid, "content":text,"author":{"user_openid":owner}})
        while adapter._background_tasks:
            await asyncio.gather(*tuple(adapter._background_tasks))
        assert adapter.send.await_count == before + 1, "expected one recorded reply"
        args = adapter.send.await_args
        return args.kwargs.get("content") or args.args[1]

    market = await receive("qa-market", "查一下最近的股票指数点数")
    print("QUOTE", market, flush=True)
    assert "腾讯证券" in market and all(x in market for x in ("上证指数","深证成指","恒生指数","道琼斯","标普","纳斯达克"))
    assert market.count("https://gu.qq.com/") == 6 and "训练数据" not in market
    subset = await receive("qa-one", "那道指呢？")
    assert "usDJI" in subset and subset.count("https://gu.qq.com/") == 1
    search = await receive("qa-web", "帮我查一下 OpenStreetMap 的官方网站")
    print("WEB",search[:650],flush=True)
    assert "openstreetmap.org" in search.lower() and "https://" in search
    calc = await receive("qa-calc", "给我实算一下 347 乘 29 再减 17 是多少，想核对我的答案。")
    print("CALC",calc,flush=True)
    assert "10046" in calc
    forbidden.assert_not_awaited()
    print("PASS real sources; QQ transport calls=0")

if __name__ == "__main__":
    from dotenv import load_dotenv
    current = Path(os.environ.get("HERMES_HOME", "/opt/data"))
    load_dotenv(current / ".env")
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        shutil.copyfile(current / "config.yaml", home / "config.yaml")
        (home / "plugins").mkdir()
        (home / "plugins/paimon-travel").symlink_to(current / "plugins/paimon-travel", target_is_directory=True)
        os.environ.update(HERMES_HOME=tmp, QQ_ALLOWED_USERS="qa-owner", QQ_APP_ID="qa", QQ_CLIENT_SECRET="qa",
                          QQ_ALLOW_ALL_USERS="false", GATEWAY_ALLOW_ALL_USERS="false", GATEWAY_ALLOWED_USERS="")
        asyncio.run(verify())
