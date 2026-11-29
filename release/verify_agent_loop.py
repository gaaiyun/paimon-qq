"""Exercise complete Hermes agent turns with real tools and a local-only official QQ adapter."""
import argparse
import asyncio
from contextlib import ExitStack
from html import unescape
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
from urllib.parse import parse_qsl, urlsplit


OWNER = "qa-owner-agent-loop"
PYTHON_LIST_PAGE = "https://docs.python.org/zh-cn/3/tutorial/datastructures.html"
CASES = {
    "web": ("OpenStreetMap 的官方网站对这个项目怎么介绍？给我能核对的原网页。",
            ("paimon_web_search", "paimon_read_page")),
    "pythonweb": ("Python 最近发布的稳定版是哪一个？请读一下 Python 官网的发布说明，按原文核对版本号，给我可打开的来源链接。",
                  ("paimon_web_search", "paimon_read_page")),
    "directpage": (f"这页 {PYTHON_LIST_PAGE} 说 list.append 和 list.extend 各会加进来什么？照原文举个很短的例子，附这页。",
                   ("paimon_read_page",)),
    "museumweb": ("故宫博物院的开放时间官网是怎么写的？按原文核实，附原网页。",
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
    soul = source / "SOUL.md"
    if not soul.is_file():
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


URL = re.compile(r"""https?://[^\s<>"'\[\]()，。；！？、（）]+""", re.I)


def citation_key(url):
    u = urlsplit(unescape(url))
    if not u.hostname or u.username or u.password:
        return None
    try:
        port = u.port
    except ValueError:
        return None
    return (u.scheme.lower(), u.hostname.lower(), port or (443 if u.scheme.lower() == "https" else 80),
            u.path or "/", tuple(sorted(parse_qsl(u.query, keep_blank_values=True))))


def cited_keys(text):
    return {key for url in URL.findall(text) if (key := citation_key(url.rstrip(".,;!")))}


def has_forecast(text, forecast):
    plain = unicodedata.normalize("NFKC", URL.sub("", text)).replace("*", "")
    lo, hi = (rf"(?<![\d.]){re.escape(format(forecast[k], 'g'))}(?![\d.])" for k in ("min_c","max_c"))
    low_then_high = re.search(lo + r"\s*(?:°?C|°|度|摄氏度)?\s*(?:到|至|[~～–—-])\s*" + hi, plain, re.I)
    labeled = re.search(r"最低[^\d\n-]{0,10}" + lo, plain) and re.search(r"最高[^\d\n-]{0,10}" + hi, plain)
    return "杭州" in plain and bool(low_then_high or labeled)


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
        # Cite the page actually read, or the forecast actually fetched, in both delivered texts.
        terminal = [v for n,v in outcomes if n == expected[-1] and v.get("status") == "ok"]
        if case == "weather":
            terminal = [v for v in terminal if v.get("day_offset") == 1 and "杭州" in v.get("city","")
                        and all(type(v.get(k)) in (int,float) for k in ("min_c","max_c"))]
        domain = {"weather":"api.open-meteo.com", "web":"openstreetmap.org", "pythonweb":"python.org",
                  "directpage":"docs.python.org", "museumweb":"dpm.org.cn"}[case]
        cited = cited_keys(final) & cited_keys(reply)
        checked = [v for v in terminal if any(k in cited and (k[1] == domain or k[1].endswith("." + domain))
                   for s in v.get("sources", []) if isinstance(s, str) and (k := citation_key(s)))]
        if case == "weather":
            checked = [v for v in checked if has_forecast(final, v) and has_forecast(reply, v)]
        elif case == "pythonweb":
            checked = [v for v in checked if any(ver in final and ver in reply
                       for ver in re.findall(r"\b3\.\d+\.\d+\b", v.get("text","")))]
        elif case == "directpage":
            assert not any(n == "paimon_web_search" for n,v in outcomes), "Direct URL unexpectedly triggered search"
            original = citation_key(PYTHON_LIST_PAGE)
            checked = [v for v in checked if original in cited and original in {citation_key(u) for u in v["sources"]}
                       and all(word in text.lower() for word in ("append","extend")
                               for text in (v.get("text",""), final, reply))]
            checked = [v for v in checked if all(re.search(r"末尾|追加|尾部|末端|到最后|列表(?:的)?最后|附加|end of|single (?:item|element)", text,re.I)
                       and re.search(r"可迭代|每(?:个|一)|逐[个项]|所有|各个|iterable|all (?:the )?(?:items|elements)", text,re.I)
                       and re.search(r"\[[^\]]*\]|(?:append|extend)\s*\([^)]", text,re.I) for text in (final,reply))]
        elif case == "museumweb":
            def facts(text):
                text = unicodedata.normalize("NFKC", text)
                times = {f"{int(h):02}:{int(m):02}" for h,m in re.findall(r"(?<!\d)([0-2]?\d)\s*[:时点]\s*([0-5]\d)(?!\d)",text)}
                if re.search(r"(?:周一|星期一|礼拜一).{0,12}(?:闭馆|不开放)|(?:闭馆|不开放).{0,12}(?:周一|星期一|礼拜一)",text):
                    times.add("closed Monday")
                return times
            checked = [v for v in checked if facts(v.get("text","")) & facts(final) & facts(reply)]
        if not checked:
            public = [{"sources":v.get("sources"), "city":v.get("city"), "day":v.get("day_offset"),
                       "min_c":v.get("min_c"), "max_c":v.get("max_c")} for v in terminal]
            raise AssertionError("Missing checked source or values: " + json.dumps(
                {"tool":public,"agent_final":final[:1200],"qq_outbox":reply[:1200]}, ensure_ascii=False))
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
    chat_media = next(module for module in tuple(sys.modules.values())
                      if getattr(module, "__file__", None) and Path(module.__file__).resolve() == home/"plugins/paimon-travel/chat_media.py")
    deliveries = {}
    page_answer = chat_media.page_reply
    def trace_page(turn, raw):
        body, mode = page_answer(turn, raw)
        deliveries.setdefault(turn.event_id, (raw,mode,body))
        return body, mode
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
        stack.enter_context(patch.object(chat_media, "page_reply", trace_page))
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
            default = runs[-1].get("final_response","")
            raw, mode, rendered = deliveries.get("qa-agent-" + case, (default, "model", default))
            try:
                calls = check(case, dict(runs[-1], final_response=rendered), reply, fixture_count)
            except AssertionError as exc:
                raise AssertionError(f"{exc}; delivery_mode={mode}; input_to_grounding={raw[:700]!r}") from exc
            assert not denied, "Unexpected QQ transport attempt"
            print("QA_RESULT " + json.dumps({"case":case, "verified":True, "delivered_content_verified":True,
                                             "model_summary_verified":mode != "source_excerpt", "delivery_mode":mode,
                                             "model_answer_before_grounding":raw[:1200], "agent_api_calls":runs[-1]["api_calls"],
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
