"""Bound Hermes tools for public facts and local calculations in the official QQ DM."""
import asyncio
from difflib import SequenceMatcher
import json
import logging
import re
import sqlite3

import httpx

from . import market_quotes, research_tools, research_flow, research_export, search_history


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


_PUBLISHER_INTRO = re.compile(
    r"(?<![A-Za-z0-9_.+#-])([A-Za-z][A-Za-z0-9+#.-]{1,47})\s*的?\s*"
    r"(?:官网|官網|官方网站|官方網站)\s*(?:的|上|怎么|怎麼|如何|怎样|怎樣|对这个项目怎么|對這個項目怎麼)*"
    r"(?:自我介绍|自我介紹|项目介绍|項目介紹|介绍|介紹|描述|简介|簡介)")


def publisher_intro_topic(text):
    # Only the project explicitly attached to the requested homepage can leave in the query.
    # Keep the traveler's explanation of the audience, workplace or example in the conversation.
    if re.search(r"^(?:转述|轉述|转发|轉發|翻译|翻譯|引用|如果|假如|模拟|模擬)|"
                 r"(?:不要|不必|不用|别|別|禁止|无需|無需).{0,5}(?:上网|上網|联网|聯網|搜|查)|"
                 r"(?:do not|don't|never)\s+(?:browse|visit|fetch|search)", text, re.I):
        return ""
    names = set(_PUBLISHER_INTRO.findall(text))
    if len(names) == 1:
        return names.pop() + " 官网"
    return ""


def _previous_search(owner, text):
    query, urls = search_history.previous(owner, text)
    publisher = publisher_intro_topic(text)
    if publisher and publisher.split()[0].casefold() not in query.casefold().split():
        return "", ()
    return query, urls


def research_request(request, *, session_id="", platform="", **_kwargs):
    """Hide a native page-read operation when this turn could only reject or replay it."""
    from .chat_media import _PAGE_ANALYSIS, bound_tool_turn, only_requested_links
    turn = bound_tool_turn()
    if (not turn or turn.session_id != session_id or getattr(platform, "value", platform) != "qqbot"
            or not isinstance(request.get("tools"), list) or not _PAGE_ANALYSIS.search(turn.request_text)):
        return
    links = message_links(turn.request_text)
    guides = {row["url"] for row in research_flow._official_guides(research_flow.search_query(turn.request_text))}
    guide_evidence = bool(guides and guides.issubset(url for url, _ in turn.page_evidence))
    if not links and not guide_evidence and not publisher_intro_topic(turn.request_text):
        return
    if request.get("tool_choice", "auto") != "auto":
        return
    strict = only_requested_links(turn.request_text)
    _, previous = _previous_search(turn.owner, turn.request_text)
    eligible = set(strict or (*links, *turn.search_urls, *previous))
    attempted = {url for url, _, _ in turn.linked_attempts}
    for url, _ in turn.page_evidence:
        attempted.add(url)
    hidden = set()
    if not eligible - attempted:
        hidden.add("paimon_read_page")
    if guide_evidence:
        hidden.update({"paimon_read_page", "paimon_web_search"})
    elif strict:
        hidden.add("paimon_web_search")
    tools = [t for t in request["tools"] if (t.get("function") or t).get("name") not in hidden]
    if len(tools) == len(request["tools"]):
        return
    updated = dict(request, tools=tools)
    if not tools:
        for key in ("tools", "tool_choice", "parallel_tool_calls"):
            updated.pop(key, None)
    return {"request": updated}


def _search_terms(proposed, text):
    if not isinstance(proposed, str) or not 1 <= len(proposed.strip()) <= 240:
        return ""
    # Keep the named subject even when Grok adds or translates search modifiers.
    # Unrelated names taken from old chats or retrieved documents never leave in a query.
    proposed = proposed.strip()
    exact = proposed.casefold() in text.casefold()
    parts = [] if exact else [match[0] for match in re.finditer(
        research_flow._GIT_COMMAND.pattern + r"|[A-Za-z0-9][A-Za-z0-9_.+#-]*|[\u3400-\u9fff]+", proposed, re.I)]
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
    from .chat_media import bound_public_request, bound_tool_turn, linked_read_status, linked_sources_only
    turn = bound_public_request()
    if not turn or not isinstance(args, dict):
        return _result("这项工具需要当前已绑定的 QQ 私聊。")
    owner, text = turn
    ctx = bound_tool_turn()
    event_id = getattr(ctx,"event_id",None)
    ticket = None
    if name in {"paimon_market_quotes", "paimon_web_search", "paimon_weather", "paimon_read_page"} and _RESTRICT.search(text):
        return _result("这条消息不适合作为公开查询。")
    if name == "paimon_outing":
        from hermes_constants import get_hermes_home
        from . import daily_life
        site = args.get("site")
        if (set(args) != {"site"} or site not in ("any","bili","zhihu","rednote","previous") or not event_id
                or _RESTRICT.search(text) or linked_sources_only() or not daily_life.invites_outing(text)):
            return _result("旅行者想一起逛、听见闻时才翻公开信息流。")
        result = daily_life.browse(get_hermes_home() / "paimon-travel",owner,event_id,site)
        sources = [s for s in result.splitlines() if s.startswith("https://")]
        data = {"kind":"outing", "status":"ok" if sources else "empty", "text":result,
                "sources":sources, "coverage":"公开卡片标题及可用简介", "trust":"untrusted_external_content"}
        if sources:
            from .chat_media import remember_search_urls
            remember_search_urls(sources)
    elif name == "paimon_market_quotes":
        symbols = args.get("symbols")
        if set(args) != {"symbols"} or not isinstance(symbols, list) or len(symbols) > len(_SYMBOLS):
            return _result("请从已支持的指数中选择。")
        if event_id:
            ticket = research_export.begin(owner,owner,event_id)
        data = market_quotes.fetch_market_quotes(symbols or None)
    elif name == "paimon_web_search":
        if linked_sources_only():
            return _result("旅行者限定使用指定原页。本轮只能引用这些页面实际读到的内容。")
        previous, _ = _previous_search(owner, text)
        proposed = args.get("topic")
        publisher = publisher_intro_topic(text)
        if publisher:
            # Model-generated extra keywords may come from the traveler's private example.
            term = publisher if isinstance(proposed, str) and publisher.split()[0].casefold() in proposed.casefold() else ""
        else:
            term = _search_terms(proposed, text + " " + previous)
        if "://" in term:
            return _result("请直接读取旅行者给出的公开网页地址。")
        if set(args) != {"topic"} or not term:
            return _result("请从本条消息选取原有关键词，用空格组合成检索词。")
        if event_id:
            ticket = research_export.begin(owner,owner,event_id)
            query = research_flow.search_query(term)
            recent = research_export.recent(owner,owner) or {}
            if query and recent.get("event_id") == event_id:
                pages = [p for p in recent["pages"] if p.get("query", "").casefold() == query.casefold()]
                if pages:
                    return json.dumps({"kind":"search","status":"ok","coverage":"page_excerpts",
                                       "trust":"untrusted_external_content","query":query,"pages":pages,
                                       "sources":[p["url"] for p in pages],"text":"同一轮已核对这些页面，可直接引用正文。"},
                                      ensure_ascii=False)
        data = research_flow.search_and_read(owner,term)
        if data.get("sources"):
            from .chat_media import remember_search_urls
            remember_search_urls(data["sources"])
            search_history.record(owner, term, data["sources"])
        from .chat_media import remember_page
        for page in data.get("pages", []):
            remember_page(dict(page,status="ok",sources=[page["url"]]))
    elif name == "paimon_read_page":
        if not ctx:
            return _result("需要当前私聊中的来源。")
        _, earlier = _previous_search(owner, text)
        latest = getattr(ctx, "latest_search_urls", ()) or earlier
        allowed = (*ctx.search_urls, *earlier, *message_links(text))
        if "url" in args and args.keys() <= {"url", "source_index"} and isinstance(args["url"], str):
            url = args["url"]
        elif set(args) == {"source_index"} and type(args["source_index"]) is int and 1 <= args["source_index"] <= len(latest):
            url = latest[args["source_index"] - 1]
        else:
            return _result("请给出最近一次搜索结果的序号（从 1 开始），或复制完整 HTTPS 地址。")
        only = linked_sources_only()
        if only and url not in only:
            return _result("旅行者限定使用本轮指定原页。")
        if url not in allowed:
            return json.dumps({"status":"invalid","available_sources":list(latest),
                               "text":"请选择实际来源序号或旅行者给出的地址。"},ensure_ascii=False)
        previous_failure = linked_read_status(url)
        if previous_failure:
            return json.dumps(previous_failure, ensure_ascii=False)
        snapshot = research_export.recent(owner,owner) or {}
        cached = next((page for page in snapshot.get("pages",[]) if page["url"] == url),None)
        if event_id:
            ticket = research_export.begin(owner,owner,event_id)
        if cached:
            data = dict(cached,kind="read_page",status="ok")
        elif only:
            from .public_pages import read_page
            data = read_page(url, allowed_urls=only)
        else:
            topic = snapshot.get("query","") if url in latest else research_flow.search_query(re.sub(r"https?://\S+", " ",text))
            found = research_flow.read_with_fallback(owner,url,allowed_urls=allowed,query=topic or "",alternatives=latest)
            page = next(iter(found.get("pages",[])),None)
            data = dict(page,kind="read_page",status="ok") if page else found
        if data.get("status") == "ok":
            data["coverage"] = "正文摘录，最多 1800 字符。只就实际收到的段落作答。"
            from .chat_media import remember_page
            remember_page(data)
        if data["status"] == "invalid":
            data["text"] = "这个地址没有出现在可读的来源里。可用 source_index 选择最近一次搜索的结果。"
            data["available_sources"] = list(latest)
    elif name == "paimon_export_research":
        from .research_chat import send_file
        if args or not ctx or not research_export.request(text):
            return _result("旅行者需要在这条消息里要求把查询资料做成文件。")
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is ctx.loop or not ctx.loop.is_running():
            return _result("这次会话未能取得文件发送通道。")
        expected = ctx.event_id if research_export.query_part(text) else None
        receipt = asyncio.run_coroutine_threadsafe(send_file(ctx.adapter,owner,ctx.event_id,expected),ctx.loop)
        try:
            reply, status = receipt.result(timeout=40)
        except TimeoutError:
            return _result("文件发送仍在等待回执。")
        data = {"status":"ok" if status in {"sent","duplicate"} else status,"text":reply}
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
    if event_id and name in {"paimon_web_search", "paimon_market_quotes", "paimon_read_page"}:
        research_export.record(owner,owner,event_id,data,ticket=ticket)
    if name == "paimon_web_search" and data.get("pages"):
        # search_and_read's human-readable text duplicates the complete excerpts in pages.
        data = dict(data, text="已打开来源，正文见 pages。结合旅行者的问题作答，引用实际用到的网页。")
    _LOG.info("QQ native tool %s status=%s", name, data.get("status"))
    return json.dumps(data, ensure_ascii=False)


def register(ctx):
    ctx.register_middleware("llm_request", research_request)
    descriptions = {
        "paimon_outing": "和旅行者逛公开卡片、挑有趣的内容。any 自选，previous 取回先前夹在手账的原链接。只就读到的标题、简介说，不能声称看完视频。",
        "paimon_market_quotes": "查沪深、香港和美国六个主要股指最新可核报价。查询近期点位必须调用，引用来源时间。空数组查六项。",
        "paimon_web_search": "查本轮公开主题，同时打开官网或可信备选。pages 内是已经读到的正文，足够就直接引用并作答。不要再打开同一页。",
        "paimon_export_research": "把这个私聊刚才实际查到的资料制成 CSV 并发回。旅行者要求文件时调用，可接在查询之后。",
        "paimon_calculate": "为本轮算术或数据计算执行隔离 Python，读取真实输出。",
        "paimon_read_page": "读取公开网页。搜索后优先按 source_index（从 1 开始）选择结果；用户直接贴链接时用 url。两者选一个。读后引用实际取得的正文和来源。",
        "paimon_weather": "查询用户提及城市今天、明天或后天的温度和降水预报。",
        "paimon_attachment": "读取本私聊最近一天收到的附件原文或统计行数。适合回答表格和文档里的具体问题。",
        "paimon_memory": "根据本轮话题检索旅行者允许回顾的经历。只用返回的资料。",
        "paimon_local_document": "根据本轮提及的笔记或文档主题，从绑定的电脑检索授权文档的少量摘录。桥接需要在线。"
    }
    for name, description in descriptions.items():
        if name == "paimon_outing":
            properties = {"site":{"type":"string","enum":["any","bili","zhihu","rednote","previous"]}}
        elif name == "paimon_market_quotes":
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
        elif name in {"paimon_memory","paimon_export_research"}:
            properties = {}
        else:
            properties = {"topic": {"type": "string", "description": "从本条消息选相关关键词。公开搜索可用空格组合，私有文档用连续原文。"}}
        schema = {"name": name, "description": description, "parameters": {"type": "object", "properties": properties,
                  "required": [] if name == "paimon_read_page" else list(properties), "additionalProperties": False}}
        def handler(args, _name=name, **kwargs):
            return _run(_name, args)
        ctx.register_tool(name=name, toolset=TOOLSET, schema=schema, handler=handler)
