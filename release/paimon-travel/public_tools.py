"""Bound Hermes tools for public facts and local calculations in the official QQ DM."""
from difflib import SequenceMatcher
import json
import logging
import re
import sqlite3

import httpx

from . import market_quotes, research_tools, search_history


TOOLSET = "paimon_public"
_LOG = logging.getLogger(__name__)
_SYMBOLS = {
    "sh000001": r"上[证證]指(?:数|數)?|上[证證][综綜]指|沪指|滬指",
    "sz399001": r"深[证證]成指|深成指",
    "hkHSI": r"恒生指(?:数|數)?|[恒恆]指|恆生指(?:数|數)?",
    "usDJI": r"道[琼瓊]斯(?:工[业業](?:平均)?)?(?:指[数數])?|道指|\bDJIA?\b",
    "usINX": r"[标標]普\s*(?:500|五百)|S\s*&\s*P\s*500",
    "usIXIC": r"[纳納]斯[达達]克(?:[综綜]合)?(?:指[数數])?|[纳納][指綜综]|\bIXIC\b",
}
_SKIP = re.compile(r"别(?:联)?网|不用(?:联)?网|不要(?:再)?(?:查|搜|联网)|不必(?:再)?(?:查|搜)|别查|別查|不用查|"
                   r"如果|假如|举例|舉例|翻[译譯]|模拟|模擬|台[词詞]|[“「『`]")
_PRICE = re.compile(r"点[位數数]?|點[位數数]?|报[价價]|報[价價]|收[盘盤]|盘中|行情|跌|[涨漲]|"
                    r"最新|最近|多少|幾多|几多|如何|怎麼[样樣]|怎么样|[现現]在|今天|昨[天日]|报一下|看一眼|查")
_OTHER = re.compile(r"历史|歷史|上周|上週|去年|上月|年初|开盘价|開盤價|走势分析|投资建议|"
                    r"(?:\d{4}[-/年]|\d{1,2}月\d{1,2}[日号號])|编制|編制|为什么|為什麼|解释|解釋|原理|是什么|是什麼|预测|預測")
_RESTRICT = re.compile(r"不(?:要|用|必)(?:再)?(?:联网|上网|搜索|搜|查)|别(?:联网|上网|搜|查)|"
                       r"別(?:聯網|上網|搜|查)|不要(?:聯網|上網)|聊天记录|聊天記錄|密码|密碼|口令|"
                       r"身份证|身份證|密钥|金鑰|验证码|驗證碼|(?<![A-Za-z0-9_])[A-Za-z]:[\\/]|"
                       r"(?:sk-|ghp_|Bearer )[\w-]{8,}|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|\b1[3-9]\d{9}\b",re.I)


def quote_request(text):
    """Return a tuple of requested symbols, an empty tuple for the overview, or None."""
    if (not isinstance(text, str) or len(text) > 320 or _SKIP.search(text) or _OTHER.search(text)
            or _RESTRICT.search(text)):
        return None
    names = tuple(key for key, pattern in _SYMBOLS.items() if re.search(pattern, text, re.I))
    if names and (_PRICE.search(text) or len(text.strip()) < 18):
        return names
    if not names and re.search(r"美股(?:三大|主要)?指[数數]", text) and _PRICE.search(text):
        return ("usDJI", "usINX", "usIXIC")
    if not names and re.search(r"(?:A股|沪深|滬深)(?:主要|两大|兩大)?指[数數]", text, re.I) and _PRICE.search(text):
        return ("sh000001", "sz399001")
    if re.search(r"(?:股票|股市|主要股|全球(?:主要)?)指[数數]|大[盘盤](?:指[数數]|点位|點位)",text) and _PRICE.search(text):
        return ()


def _result(text):
    return json.dumps({"status": "unavailable", "text": text}, ensure_ascii=False)


def message_links(text):
    # Keep the exact link supplied in this message, including its path and query.
    # The page reader still checks the scheme, DNS addresses, port and TLS.
    return tuple(link.rstrip(".,;:!?") for link in re.findall(
        r"""https://[^\s<>"'()\[\]{}，。！？；、（）【】《》「」]+""", text)[:8])


def _search_terms(proposed, text):
    if not isinstance(proposed, str) or not 1 <= len(proposed.strip()) <= 240:
        return ""
    # Keep the named subject even when Grok adds or translates search modifiers.
    # Unrelated names taken from old chats or retrieved documents never leave in a query.
    proposed = proposed.strip()
    exact = proposed.casefold() in text.casefold()
    parts = [] if exact else re.findall(r"[A-Za-z0-9][A-Za-z0-9_.+#-]*|[\u3400-\u9fff]+", proposed)
    modifiers = {"official", "website", "site", "about", "project", "description", "introduction",
                 "官网", "官方网站", "官方網站", "项目介绍", "項目介紹", "项目简介", "介绍", "最新"}
    anchored = [proposed] if exact else []
    for part in parts:
        if part.casefold() in modifiers:
            continue
        if part.casefold() in text.casefold():
            anchored.append(part)
        elif re.fullmatch(r"[\u3400-\u9fff]+", part):
            # A model often joins Chinese keywords which the traveler separated by a sentence.
            blocks = SequenceMatcher(None, part, text, autojunk=False).get_matching_blocks()
            anchored.extend(part[i:i+n] for i, _, n in blocks if n >= 2)
    if not anchored:
        return ""
    topic = " ".join(anchored)
    if re.search(r"最新|最近|当前|當前|latest|current", text, re.I) and not re.search(r"最新|最近|latest|current", topic, re.I):
        anchored.append("最新稳定版" if re.search(r"[稳穩]定|stable", text, re.I) else "最新")
    if re.search(r"官[网網]|官方[网網]站|official", text, re.I) and not re.search(r"官[网網]|官方|official", topic, re.I):
        anchored.append("官网")
    return " ".join(dict.fromkeys(anchored))


def _run(name, args):
    from .chat_media import bound_public_request
    turn = bound_public_request()
    if not turn or not isinstance(args, dict):
        return _result("这项工具需要当前已绑定的 QQ 私聊。")
    owner, text = turn
    if name in {"paimon_market_quotes", "paimon_web_search", "paimon_weather", "paimon_read_page"} and _RESTRICT.search(text):
        return _result("这条消息不适合作为公开查询。")
    if name == "paimon_market_quotes":
        symbols = args.get("symbols")
        if set(args) != {"symbols"} or not isinstance(symbols, list) or len(symbols) > len(_SYMBOLS):
            return _result("请从已支持的指数中选择。")
        data = market_quotes.fetch_market_quotes(symbols or None)
    elif name == "paimon_web_search":
        previous, _ = search_history.previous(owner, text)
        term = _search_terms(args.get("topic"), text + " " + previous)
        if "://" in term:
            return _result("请直接读取旅行者给出的公开网页地址。")
        if set(args) != {"topic"} or not term:
            return _result("请从本条消息选取原有关键词，用空格组合成检索词。")
        data = research_tools.run_research(owner, "search", term)
        if data.get("sources"):
            from .chat_media import remember_search_urls
            remember_search_urls(data["sources"])
            search_history.record(owner, term, data["sources"])
    elif name == "paimon_read_page":
        from .chat_media import bound_tool_turn
        from .public_pages import read_page
        ctx = bound_tool_turn()
        if not ctx:
            return _result("需要当前私聊中的来源。")
        _, earlier = search_history.previous(owner, text)
        latest = getattr(ctx, "latest_search_urls", ()) or earlier
        allowed = (*ctx.search_urls, *earlier, *message_links(text))
        if set(args) == {"source_index"} and type(args["source_index"]) is int and 1 <= args["source_index"] <= len(latest):
            url = latest[args["source_index"] - 1]
        elif set(args) == {"url"} and isinstance(args["url"], str):
            url = args["url"]
        else:
            return _result("请给出最近一次搜索结果的序号（从 1 开始），或复制完整 HTTPS 地址。")
        data = read_page(url, allowed_urls=allowed)
        if data.get("status") == "ok":
            data["coverage"] = "正文摘录，最多 1800 字符。只就实际收到的段落作答。"
            from .chat_media import remember_page
            remember_page(data)
        if data["status"] == "invalid":
            data["text"] = "这个地址没有出现在可读的来源里。可用 source_index 选择最近一次搜索的结果。"
            data["available_sources"] = list(latest)
    elif name == "paimon_calculate":
        code = args.get("code")
        if set(args) != {"code"} or not isinstance(code, str) or not 0 < len(code) <= 4000:
            return _result("请给出本轮计算所需的简短 Python 程序。")
        data = research_tools.run_research(owner, "python", code)
    elif name in {"paimon_weather", "paimon_memory", "paimon_attachment", "paimon_local_document"}:
        from .companion_functions import respond
        try:
            data = respond(name, args, owner, text)
        except (OSError, ValueError, sqlite3.Error, httpx.HTTPError, KeyError, IndexError):
            return _result("本次没有取到可核验的结果。")
    else:
        return _result("未知工具。")
    _LOG.info("QQ native tool %s status=%s", name, data.get("status"))
    return json.dumps(data, ensure_ascii=False)


def register(ctx):
    descriptions = {
        "paimon_market_quotes": "查沪深、香港和美国六个主要股指最新可核报价。查询近期点位必须调用，引用来源时间。空数组查六项。",
        "paimon_web_search": "从公开网页检索本轮消息提及的主题。查询现状、新闻、来源及近期事实时使用，依据实际返回的链接作答。",
        "paimon_calculate": "为本轮算术或数据计算执行隔离 Python，读取真实输出。",
        "paimon_read_page": "读取公开网页。搜索后优先按 source_index（从 1 开始）选择结果；用户直接贴链接时用 url。两者选一个。读后引用实际取得的正文和来源。",
        "paimon_weather": "查询用户提及城市今天、明天或后天的温度和降水预报。",
        "paimon_attachment": "读取本私聊最近一天收到的附件原文或统计行数。适合回答表格和文档里的具体问题。",
        "paimon_memory": "根据本轮话题检索旅行者允许回顾的经历。只用返回的资料。",
        "paimon_local_document": "根据本轮提及的笔记或文档主题，从绑定的电脑检索授权文档的少量摘录。桥接需要在线。"
    }
    for name, description in descriptions.items():
        if name == "paimon_market_quotes":
            properties = {"symbols": {"type": "array", "items": {"type": "string", "enum": list(_SYMBOLS)}, "maxItems": 6}}
        elif name == "paimon_calculate":
            properties = {"code": {"type": "string", "description": "把本次运算写成纯 Python 算式或程序，print 答案。仅支持算术、math 与 statistics。"}}
        elif name == "paimon_read_page":
            properties = {"source_index": {"type": "integer", "minimum": 1, "maximum": 6, "description": "最近一次搜索中从 1 开始的序号。"},
                          "url": {"type": "string", "description": "旅行者给出的完整 HTTPS 地址。"}}
        elif name == "paimon_weather":
            properties = {"city": {"type":"string", "description":"本轮原话中的城市名称"}, "day":{"type":"integer","enum":[0,1,2]}}
        elif name == "paimon_attachment":
            properties = {"operation":{"type":"string","enum":["read","count"]}}
        elif name == "paimon_memory":
            properties = {}
        else:
            properties = {"topic": {"type": "string", "description": "从本条消息选相关关键词。公开搜索可用空格组合，私有文档用连续原文。"}}
        schema = {"name": name, "description": description, "parameters": {"type": "object", "properties": properties,
                  "required": [] if name == "paimon_read_page" else list(properties), "additionalProperties": False}}
        def handler(args, _name=name, **kwargs):
            return _run(_name, args)
        ctx.register_tool(name=name, toolset=TOOLSET, schema=schema, handler=handler)
