"""Short-lived evidence and CSV replies for one authenticated QQ conversation."""

import csv
from copy import deepcopy
import io
import os
import re
from threading import Lock
from time import monotonic
import unicodedata
from urllib.parse import parse_qsl, urlsplit

from . import research_tools
from .research_facts import excerpt, facts


_TTL = 900
_lock = Lock()
_recent = {}
_kinds = {"search", "read_page", "market_quotes"}
_translate = str.maketrans(dict(pair for pair in (
    "幫帮 剛刚 將将 檔档 發发 傳传 給给 數数 據据 匯汇 輸输 導导 結结 這这 帶带 來来 "
    "請请 個个 裡里 網网 頁页 題题 製制 訊讯 與与 內内 為为 張张 檢检 詢询 轉转 錄录"
).split()))
_file = r"(?:csv(?:\s*(?:文件|档案|表格|表))?|文件|档案|附件|电子表格|表格|数据表|一张表)"
_actions = re.compile(
    r"(?:导出|汇出|输出|生成|做|制[作成]|制|存|整理|汇总|打包|转[换換]?|写)"
    r"\s*(?:成|为|出)?\s*(?:一[个份张]|个|份)?\s*(?:(?:可以?|能)下[载載]的)?\s*" + _file
    + r"|(?:发|传|给)(?:我|给我)?(?:一[份个]|个|份)?\s*" + _file
    + r"|" + _file + r"(?:格式)?\s*(?:给我|发我|发给我|传给我|发过来)", re.I)
_exclude = re.compile(
    r"不要|不用|无需|别|別|不想|不必|不需要|先不|如果|假如|假设|翻译|翻譯|转述|"
    r"能做什么|能做什麼|能导出哪些|支持.{0,4}格式|[「」『』“”\"‘’`]|[A-Za-z]:[\\/]|"
    r"原附件|上传的|上傳的|刚传|刚发|我发的|我传的|聊天记录|聊天紀錄|聊天記錄|"
    r"笔记|筆記|日记|日記|我的|私密|隐私|隱私|邮件|郵件|邮箱|郵箱|密码|密碼|令牌|凭据|憑據|"
    r"群聊|群里|群組|转发|转寄|發送到|发送到|发到|寄到|(?:给|至)(?!我|予)(?:他|她|群|同事|朋友|别人|其他)|"
    r"本地文件|这[份个张]?附件|那[份个张]?附件|传来|电脑|電腦|pdf|xlsx?|word|docx|图片|截[图圖]|[\r\n]", re.I)
_reference = re.compile(r"查到|查[的过過]|查询|检索|搜索|搜到|行情|点位|數值|资料|資料|数据|结果|"
                        r"上[一轮輪次]|(?:刚才|刚刚|前面|上面|以前|刚查)的|这[些个](?:来源|内容|消息)")
_short_words = re.compile(r"(?:派蒙|请|帮|麻烦|你|我|能不能|能否|可不可以|可以|一下|就|那|也|再|把|它|这个|这些|"
                    r"给|做|制|成|存|个|份|一|张|整理|导出|汇出|输出|生成|转|发|传|回|过|来|以|为|的|可下载|格式|"
                    r"文件|档案|表格|数据表|附件|CSV|吗|嗎|嘛|吧|呀|呢|[，, 。？！?!])", re.I)
_split = re.compile(r"[，,。；;！？!?]+\s*(?:然后|然後|再|并且|並且|顺便|順便|并|並)?\s*|"
                    r"(?:然后|然後|再|并且|並且|顺便|順便|并|並)(?=把|将|请|帮|给|做|整理|导出|生成|发|制)")
_reference_words = re.compile(r"(?:派蒙|请|帮|麻烦|你|我|把|将|刚才|刚刚|这次|上次|上一轮|上轮|方才|刚|"
                              r"查询|查到|搜到|检索|搜索|的|那些|这些|这个|结果|数据|资料|来源|[，, 。？！?! ])")
_link = re.compile(r"https?://[^\s，。；！？、<>\"]+", re.I)


def _export_clause(line):
    if re.search(r"怎么|怎麼|如何|https?://", line, re.I):
        return False
    if not _reference.search(line) and _short_words.sub("", line):
        return False
    return bool(_actions.search(line) or _reference.search(line) and re.search(r"导出(?:来|一下|给我|[。！？?! ]*$)", line))


def _parts(text):
    if not isinstance(text, str) or not 1 <= len(text) <= 1200:
        return False, ""
    original = text.strip()
    line = original.translate(_translate)
    if any(not _url(m[0]) for m in _link.finditer(line)):
        return False, ""
    without_links = _link.sub("网页", line)
    if (_exclude.search(without_links)
            or re.search(r"(?:发|传|送|寄)给(?!我)|(?:文件|表格|csv)给(?!我)|"
                         r"给我(?:和|与|们|們|家|爸|妈|媽|同事|同学|同學|朋友|老板|老闆|对[象方]|對[象方]|[兄弟姐妹])",
                         without_links, re.I)):
        return False, ""
    for separator in reversed(list(_split.finditer(line))):
        prefix, command = line[:separator.start()].strip(), line[separator.end():].strip()
        if len(command) <= 180 and _export_clause(command):
            if not _reference_words.sub("", prefix) or _export_clause(prefix):
                return True, ""
            public_prefix = _link.sub("网页", prefix).translate(research_tools._VERBS)
            if "附件" in prefix or research_tools._PRIVATE_TOPIC.search(public_prefix):
                return False, ""
            return True, original[:separator.start()].strip()
    return len(line) <= 180 and _export_clause(line), ""


def request(text):
    """Recognize a direct file request; public tools never choose the recipient."""
    return _parts(text)[0]


def query_part(text):
    """The original research clause, or empty for an export of existing evidence."""
    return _parts(text)[1]


def _key(owner, chat_id):
    if (isinstance(owner, str) and owner and owner == os.getenv("QQ_ALLOWED_USERS")
            and isinstance(chat_id, str) and 0 < len(chat_id) <= 512):
        return owner, chat_id


def _lookup(key, now):
    # Called under the lock. Expired evidence is removed on any access.
    for stale in [k for k, entry in _recent.items() if entry["expires"] <= now]:
        del _recent[stale]
    return _recent.get(key)


def _new(key, event_id, now):
    entry = {"event_id": event_id, "ticket": object(), "expires": now + _TTL,
             "query": "", "pages": {}, "quotes": {}, "results": {}}
    if key not in _recent and len(_recent) >= 32:
        del _recent[min(_recent, key=lambda k: _recent[k]["expires"])]
    _recent[key] = entry
    return entry


def begin(owner, chat_id, event_id):
    """Mark query start so a slower, superseded tool cannot overwrite it."""
    key = _key(owner, chat_id)
    if not key or not isinstance(event_id, str) or not 0 < len(event_id) <= 512:
        return None
    with _lock:
        now = monotonic()
        entry = _lookup(key, now)
        if not entry or entry["event_id"] != event_id:
            entry = _new(key, event_id, now)
        return entry["ticket"]


def _field(value, limit):
    return value[:limit].replace("\x00", "") if isinstance(value, str) else ""


def _url(value):
    if not isinstance(value, str) or not research_tools._public_link(value):
        return ""
    parts = urlsplit(value)
    if any(re.search(r"(?:token|password|signature|credential|secret|api.?key|^sig$|^key$)", key, re.I)
           for component in (parts.query, parts.fragment) for key, _ in parse_qsl(component)):
        return ""
    return value


def _sources(data):
    sources = data.get("sources")
    return [url for item in sources[:12] if (url := _url(item))] if isinstance(sources, (tuple, list)) else []


def _page(data):
    if not isinstance(data, dict) or data.get("status") != "ok":
        return None
    sources = _sources(data)
    url = data.get("url") or (sources[0] if sources else "")
    body = _field(data.get("text"), 5000).strip()
    if not body or len(sources) != 1 or sources[0] != url:
        return None
    return {"url": url, "sources": [url], "text": body, "title": _field(data.get("title"), 250),
            "source_type": _field(data.get("source_type"), 32) or "web",
            "source_basis": _field(data.get("source_basis"), 300)}


def _search_rows(data):
    # Legacy search returns numbered blocks with the verified URL on its own line.
    sources = _sources(data)
    body = _field(data.get("text"), 9000)
    rows = []
    for block in re.split(r"\n(?=\d+\. )", body):
        lines = block.strip().splitlines()
        if len(lines) >= 2 and lines[-1] in sources and (title := re.fullmatch(r"\d+\. (.+)", lines[0])):
            rows.append({"title": title[1][:250], "snippet": "\n".join(lines[1:-1])[:600], "url": lines[-1]})
    if not rows and len(sources) == 1 and body.endswith("发布说明：" + sources[0]):
        rows.append({"title": "Python 发布说明", "snippet": body.splitlines()[0][:600], "url": sources[0]})
    return rows


_quote_fields = ("symbol", "name", "price", "previous_close", "change", "change_percent", "as_of",
                 "timezone", "quote_kind", "time_label")


def record(owner, chat_id, event_id, result, *, ticket=None):
    """Accept a real public-tool result only. Private tools have no storage path."""
    key = _key(owner, chat_id)
    if not key or not isinstance(result, dict) or result.get("kind") not in _kinds:
        return
    if ticket is None:
        ticket = begin(owner, chat_id, event_id)
    if ticket is None:
        return
    pages, quotes, rows = [], [], []
    if result.get("status") in {"ok", "partial"}:
        kind = result["kind"]
        if kind == "market_quotes":
            for item in (result.get("quotes") or [])[:12]:
                if not isinstance(item, dict) or not (url := _url(item.get("source_url"))):
                    continue
                quote = {k: _field(item.get(k), 120) for k in _quote_fields}
                if quote["symbol"] and quote["price"] and quote["as_of"]:
                    quotes.append({**quote, "source_url": url})
        else:
            candidates = result.get("pages", [result] if kind == "read_page" else [])
            pages = [page for item in candidates[:12] if (page := _page(item))]
            if kind == "search" and "pages" not in result:
                rows = _search_rows(result)
    with _lock:
        now = monotonic()
        entry = _lookup(key, now)
        if not entry or entry["event_id"] != event_id or entry["ticket"] is not ticket:
            return
        query = _field(result.get("query"), 240).strip()
        if query and not research_tools._PRIVATE_TOPIC.search(query.translate(research_tools._VERBS)):
            entry["query"] = query
        entry["status"] = result.get("status")
        for field, items, index in (("pages", pages, "url"), ("quotes", quotes, "symbol"), ("results", rows, "url")):
            for item in items:
                if item[index] in entry[field] or len(entry[field]) < 12:
                    item["query"] = entry["query"]
                    entry[field][item[index]] = item


def recent(owner, chat_id):
    """Return a detached, public-only snapshot for a follow-up in the same chat."""
    key = _key(owner, chat_id)
    if not key:
        return None
    with _lock:
        entry = _lookup(key, monotonic())
        if not entry or not any(entry[k] for k in ("pages", "quotes", "results")):
            return None
        data = {k: deepcopy(list(entry[k].values())) for k in ("pages", "quotes", "results")}
        sources = [item["url"] for item in data["pages"] + data["results"]]
        sources.extend(item["source_url"] for item in data["quotes"])
        return {**data, "event_id": entry["event_id"], "query": entry["query"], "sources": list(dict.fromkeys(sources))}


def failed_topic(owner, chat_id):
    key = _key(owner, chat_id)
    with _lock:
        entry = _lookup(key,monotonic()) if key else None
        if entry and entry.get("status") in {"unavailable","empty","busy"} and not any(entry[k] for k in ("pages","quotes","results")):
            return entry["query"]
    return ""


def _cell(value):
    probe = unicodedata.normalize("NFKC", value).lstrip(" \t\r\n\ufeff\u200b").lstrip()
    if (probe.startswith(("=", "+", "-", "@")) and not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", value)
            or value.startswith(("\t", "\r", "\n"))):
        return "'" + value
    return value


def export(owner, chat_id, *, expected_event=None):
    data = recent(owner, chat_id)
    if not data or expected_event is not None and data["event_id"] != expected_event:
        return "这个私聊最近 15 分钟没有可导出的本轮查询结果。", None
    rows = []
    query = data["query"]
    for page in data["pages"]:
        fields = facts(page["text"], page["title"])
        if not fields:
            fields = [{"context": "", "field": "", "value": "", "excerpt": excerpt(page["text"])}]
        for fact in fields:
            rows.append([page.get("query") or query, "网页正文摘录", page["title"], fact["excerpt"], page["url"],
                         page["source_type"], page["source_basis"], fact["context"], fact["field"], fact["value"]])
    if not data["pages"]:
        for item in data["results"]:
            rows.append([item.get("query") or query, "搜索摘要", item["title"], item["snippet"], item["url"], "", "", "", "", ""])
    for quote in data["quotes"]:
        rows.append([quote.get("query") or query, "指数行情", quote["name"], "", quote["source_url"], "", "", "", "", "",
                     *(quote[k] for k in ("symbol", "price", "previous_close", "change", "change_percent",
                                         "as_of", "timezone", "quote_kind"))])
    header = ["查询主题", "资料类型", "名称或标题", "正文摘录或摘要", "来源链接", "来源类型", "来源判断依据",
              "适用范围", "项目", "值"]
    if data["quotes"]:
        header.extend(["代码", "点位", "前收盘", "涨跌点数", "涨跌幅（%）", "来源更新时间", "时区", "报价类型"])
    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    writer.writerow(header)
    for row in rows:
        writer.writerow([_cell(cell) for cell in row] + [""] * (len(header) - len(row)))
    return f"已整理 {len(rows)} 条查询结果，每条都附有来源。", (buf.getvalue().encode("utf-8-sig"), "查询结果.csv")
