"""Exercise complete Hermes agent turns with real tools and a local-only official QQ adapter."""
import argparse
import asyncio
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
from secrets import randbelow
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from unittest.mock import AsyncMock, patch


OWNER = "qa-owner-agent-loop"
CASES = {
    "web": ("OpenStreetMap 的官方网站对这个项目怎么介绍？给我能核对的原网页。",
            ("paimon_web_search", "paimon_read_page")),
    "calc": ("我有 347 箱，每箱 29 件，盘点时少了 17 件。最后到底有几件？我想核对账。",
             ("paimon_calculate",)),
    "weather": ("杭州明天清早出门，最低和最高温各是多少？给我预报出处。",
                ("paimon_weather",)),
    "attachment": ("我刚发来的清单中，青瓷杯那一行的数量是多少？帮我核对原文。",
                   ("paimon_attachment",)),
}


def prepare(source, plugin, home):
    # Import Hermes only AFTER selecting the fresh home; some modules cache its path on import.
    from dotenv import dotenv_values
    import yaml

    config = yaml.safe_load((source / "config.yaml").read_text(encoding="utf-8"))
    fresh = {k: config[k] for k in ("model", "custom_providers", "providers") if k in config}
    if not isinstance(fresh.get("model"), dict):
        raise ValueError("Expected the model block of a configured Hermes QA profile")
    agent = config.get("agent") or {}
    fresh["agent"] = {"verify_on_stop": agent.get("verify_on_stop", False), "max_turns": agent.get("max_turns", 6)}
    fresh.update(plugins={"enabled":["paimon-travel"]}, mcp_servers={},
                 platform_toolsets={"qqbot":["paimon_public"],"cli":[],"cron":[]},
                 gateway={"multiplex_profiles":False, "max_concurrent_sessions":1},
                 qqbot={"enabled":True, "dm_policy":"allowlist", "group_policy":"disabled",
                        "allow_from":[OWNER], "allow_admin_from":[OWNER], "user_allowed_commands":["paimon-travel"]})
    (home / "config.yaml").write_text(yaml.safe_dump(fresh, allow_unicode=True), encoding="utf-8")
    shutil.copytree(plugin, home / "plugins/paimon-travel", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    soul = Path(__file__).resolve().parents[1] / "SOUL.md"
    if soul.is_file():
        shutil.copyfile(soul, home / "SOUL.md")
    # Select only model settings from dotenv; no real QQ credentials or owner binding enter QA.
    for key, value in dotenv_values(source / ".env").items():
        if value and (key.startswith(("OPENAI_", "XAI_", "GROK_", "CUSTOM_")) or key in {"LLM_API_KEY","LLM_BASE_URL"}):
            os.environ.setdefault(key, value)
    os.environ.update(HERMES_HOME=str(home), QQ_APP_ID="qa", QQ_CLIENT_SECRET="qa",
                      QQ_ALLOWED_USERS=OWNER, QQBOT_HOME_CHANNEL=OWNER, QQ_ALLOW_ALL_USERS="false", GATEWAY_ALLOW_ALL_USERS="false",
                      GATEWAY_ALLOWED_USERS="", PAIMON_WINDOWS_BRIDGE="false")


def tool_results(messages):
    start = max((i for i, m in enumerate(messages) if m.get("role") == "user"), default=0)
    calls, outcomes = {}, []
    for m in messages[start:]:
        for c in m.get("tool_calls") or []:
            calls[c["id"]] = c["function"]["name"]
        if m.get("role") == "tool":
            raw = m.get("content")
            if isinstance(raw, list):
                raw = "".join(x.get("text","") for x in raw if isinstance(x, dict))
            try:
                value = json.loads(raw)
            except (TypeError, ValueError):
                value = {}
            name = calls.get(m.get("tool_call_id"))
            if name:
                outcomes.append((name, value if isinstance(value, dict) else {}))
    return outcomes


def check(case, result, reply, fixture_count):
    assert result.get("completed") and not result.get("failed"), "Hermes did not complete the turn"
    assert result.get("api_calls", 0) >= 2, "Expected model selection and post-tool synthesis"
    final = result.get("final_response") or ""
    assert final.strip() and reply.strip(), "No final answer in agent/outbox"
    outcomes = tool_results(result.get("messages", []))
    expected = CASES[case][1]
    cursor, observed = 0, []
    for name, data in outcomes:
        observed.append((name, data.get("status")))
        if cursor < len(expected) and name == expected[cursor] and data.get("status") == "ok":
            cursor += 1
    assert cursor == len(expected), f"Expected successful ordered calls {expected}; observed {observed}"
    used = [v for name,v in outcomes if name in expected and v.get("status") == "ok"]
    evidence = "\n".join(json.dumps(v, ensure_ascii=False) for v in used)
    if case in {"calc", "attachment"}:
        number = "10046" if case == "calc" else str(fixture_count)
        def contains_number(raw):
            raw = unicodedata.normalize("NFKC", raw)
            grouped = re.sub(r"(?<=\d)[, \u2009\u202f](?=\d{3}(?!\d))", "", raw)
            if re.search(r"(?<!\d)" + number + r"(?!\d)", grouped):
                return True
            return case == "calc" and re.search(r"一[万萬]零?四十六|壹[万萬]零?肆拾[陆陸]", raw)
        if not all(contains_number(s) for s in (evidence, final, reply)):
            def preview(s):
                s = re.sub(r"(?i)(?:https?://\S+|(?:sk-|Bearer\s+)\S+|[\w.+-]+@[\w.-]+\.[a-z]+)", "[redacted]", s)
                return s[:500]
            diagnostic = {"expected":number, "tool":[preview(str(v.get("text",""))) for v in used],
                          "agent_final":preview(final), "qq_outbox":preview(reply)}
            raise AssertionError("Answer differs from actual tool output: " + json.dumps(diagnostic, ensure_ascii=False))
    else:
        links = {u.rstrip(".,)") for v in used for u in v.get("sources", []) if isinstance(u, str)}
        links.update(re.findall(r'https?://[A-Za-z0-9./_?=&%:#-]+', evidence))
        assert any(u in reply and u in final for u in links), "The source in the recorded reply was absent from tool results"
        if case == "web":
            assert "openstreetmap.org" in reply.lower() and "openstreetmap.org" in evidence.lower()
        else:
            numbers = set(re.findall(r"(?<!\d)-?\d+(?:\.\d+)?(?=[–—~至℃°])", evidence))
            assert numbers and any(n in reply for n in numbers) and "杭州" in reply, "Forecast lacks checked temperature or city"
    return observed


async def verify(home, cases):
    from gateway.config import Platform, load_gateway_config
    from gateway.platforms.base import SendResult, cache_document_from_bytes, get_document_cache_dir
    from gateway.platforms.qqbot.adapter import QQAdapter
    from gateway.run import GatewayRunner
    from hermes_cli.plugins import discover_plugins, get_plugin_command_handler
    from model_tools import get_tool_definitions
    from run_agent import AIAgent

    discover_plugins()
    assert get_plugin_command_handler("paimon-travel")
    schemas = get_tool_definitions(enabled_toolsets=["paimon_public"], quiet_mode=True)
    names = {s["function"]["name"] for s in schemas}
    expected = {tool for case in cases for tool in CASES[case][1]}
    assert expected <= names and all(n.startswith("paimon_") for n in names), f"Unexpected tool inventory: {sorted(names)}"
    cfg = load_gateway_config()
    adapter = QQAdapter(cfg.platforms[Platform.QQBOT])
    assert adapter._allow_from == [OWNER] and not adapter._is_dm_intake_allowed("other")
    runner = GatewayRunner(cfg)
    assert runner.session_store.sessions_dir.resolve() == home / "sessions"
    assert get_document_cache_dir().resolve().is_relative_to(home)
    runner.adapters[Platform.QQBOT] = adapter
    adapter.set_message_handler(runner._handle_message)
    answers, runs, denied = [], [], []
    fixture_count = 10000 + randbelow(90000)

    async def outbox(chat_id, content, *args, **kwargs):
        assert chat_id == OWNER
        answers.append(content)
        return SendResult(success=True, message_id=f"captured-{len(answers)}")

    async def refuse(*args, **kwargs):
        denied.append(True)
        raise AssertionError("QQ transport disabled")

    async def fixture(url, mime, filename):
        assert (url, mime, filename) == ("https://fixture.invalid/inventory.csv", "text/csv", "inventory.csv")
        return cache_document_from_bytes(f"物品,数量\n青瓷杯,{fixture_count}\n".encode(), filename)

    original = AIAgent.run_conversation
    def traced(agent, *args, **kwargs):
        result = original(agent, *args, **kwargs)
        runs.append(result)
        return result

    async def receive(mid, text, **extra):
        before = len(answers)
        await adapter._on_message("C2C_MESSAGE_CREATE", {"id":mid, "content":text, "author":{"user_openid":OWNER}, **extra})
        while adapter._background_tasks:
            await asyncio.gather(*tuple(adapter._background_tasks))
        assert len(answers) > before, "The QQ recording outbox received no reply"
        return "\n".join(answers[before:])

    with ExitStack() as stack:
        stack.enter_context(patch.object(AIAgent, "run_conversation", traced))
        for name, method in {"send":outbox, "send_typing":AsyncMock(), "_api_request":refuse,
                             "_upload_local_file":refuse, "_download_and_cache":fixture}.items():
            stack.enter_context(patch.object(adapter, name, method))
        for case in cases:
            if case == "attachment":
                await receive("qa-upload", "", attachments=[{"content_type":"text/csv","filename":"inventory.csv",
                                                             "url":"https://fixture.invalid/inventory.csv"}])
            question = CASES[case][0]
            before = len(runs)
            reply = await receive("qa-agent-" + case, question)
            if len(runs) != before + 1:
                reason = re.sub(r"(?:https?://\S+|(?:sk-|Bearer\s+)\S+)", "[redacted]", reply[:220])
                raise AssertionError(f"{case}: completed agent calls={len(runs)-before}, recorded reply={reason!r}")
            calls = check(case, runs[-1], reply, fixture_count)
            assert not denied, "Unexpected QQ transport attempt"
            print("QA_RESULT " + json.dumps({"case":case, "verified":True, "agent_api_calls":runs[-1]["api_calls"],
                                             "tools":calls, "reply":reply, "qq_http_calls":0}, ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=Path(os.environ.get("HERMES_HOME","/opt/data")),
                        help="read the model configuration from this profile")
    parser.add_argument("--plugin", type=Path, help="plugin directory to stage; defaults to the source profile plugin")
    parser.add_argument("--case", dest="cases", choices=tuple(CASES), action="append",
                        help="run only the selected case; repeat to combine")
    parser.add_argument("--timeout", type=int, default=180, help="timeout in seconds per selected case")
    args = parser.parse_args()
    if Path("/opt/hermes/run_agent.py").is_file():
        sys.path.insert(0, "/opt/hermes")
    cases = args.cases or list(CASES)
    if args.timeout <= 0 or len(cases) != len(set(cases)):
        parser.error("Choose each case once and a positive timeout")
    with tempfile.TemporaryDirectory(prefix="paimon-agent-loop-") as tmp:
        home = Path(tmp).resolve()
        prepare(args.home.resolve(), (args.plugin or args.home / "plugins/paimon-travel").resolve(), home)
        # A fresh interpreter also closes Hermes log handles and any model threads
        # before the parent removes the temporary profile on Windows.
        subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), "--qa-worker", *cases],
                       check=True, timeout=args.timeout * len(cases))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--qa-worker"]:
        home = Path(os.environ["HERMES_HOME"]).resolve()
        assert home.name.startswith("paimon-agent-loop-") and os.environ.get("QQ_ALLOWED_USERS") == OWNER
        if Path("/opt/hermes/run_agent.py").is_file():
            sys.path.insert(0, "/opt/hermes")
        asyncio.run(verify(home, sys.argv[2:]))
    else:
        main()
