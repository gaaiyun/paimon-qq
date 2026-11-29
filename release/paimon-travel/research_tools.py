"""On-demand web research and Linux-kernel-isolated CPython for a bound QQ DM."""

from contextvars import ContextVar
from html import unescape
from html.parser import HTMLParser
import json
import os
import re
import subprocess
import sys
from threading import BoundedSemaphore, Lock
from time import monotonic
from urllib.parse import parse_qs, unquote, urljoin, urlsplit
from xml.etree import ElementTree


_PREFIX = r"^(?:小?派蒙[，,！! ]*)?(?:(?:请你|请|麻烦你|麻烦|你帮我|帮我|帮忙|你能不能|你能|你可以|能不能|能否|能(?=查|搜|联网|上网)|可以|实际|直接)\s*)*"
_SEARCH = re.compile(_PREFIX + r"(?:联网(?:搜索|查找|查询|搜一搜|搜搜|搜|查一查|查查|查|看看)?|(?:上网|在网上|到网上|网上)(?:搜索|查找|查询|搜一搜|搜搜|搜|查一查|查查|查|看看)|网搜|搜索|搜一搜|搜一下)\s*(?:一下子|一下|下)?[：:，, ]*(.*)$", re.I)
_CODE = re.compile(_PREFIX + r"(?:运行|跑|执行)(?:一[下遍]|一下子|下)?(?:这段|下面这段|下面的|这份)?\s*(?:Python(?:\s*代码|\s*程序)?|代码(?=\s*[：:\n]\s*`{3}python))\s*[：:\n]\s*(.+)$", re.I | re.S)
_CALC = re.compile(_PREFIX + r"用\s*Python\s*(?:帮我)?(?:计算|算一算|算)(?:一下)?[：:,， ]*(.+)$", re.I)
_SOURCES = re.compile(r"[，,、 ]*(?:请)?(?:带(?:上)?|给(?:出)?|附(?:上)?|提供)(?:可靠|官方|可核查的)?(?:来源|出处)(?:链接|连结)?[！!。.?？ ]*$")
_PYTHON_RELEASE = re.compile(r"python\s*(?:3\s*)?(?:的)?(?:现在|目前|最新|最近|刚刚|发布|推出|稳定|正式|的|\s){0,16}版"
                             r"|(?:最新|最近)(?:发布的|的)?\s*python\s*(?:3\s*)?(?:稳定|正式)?版", re.I)
_POOL = BoundedSemaphore(2)
_SEARCH_DEADLINE = ContextVar("paimon_search_deadline", default=None)
_USE_RELEASE_INDEX = ContextVar("paimon_use_release_index", default=True)
_MWMBL_LOCK = Lock()
_MWMBL_LAST = float("-inf")
_SITE_SCOPE = re.compile(r"(?:^|\s)site:([a-z0-9-]+(?:\.[a-z0-9-]+)+)(?=\s|$)", re.I)
_LATEST_LINK = re.compile(br'<a\s+[^>]{0,100}href="(/downloads/release/python-\d+/)"[^>]*>Download Python (3\.\d+\.\d+)</a>')
_QUESTION_START = r"(?:(?:你好|您好|嗨|哈喽|小?派蒙)[，,！! ]*)*(?:所以)?(?:你|妳)?(?:现在|目前|到底|真的|原来|都|还|已经|应该是|应该|是不是)*"
_QUESTION_END = r"(?:的?(?:能力|功能|工具))?(?:的|了|是|对|吗|么|啊|呢|吧|嘛|呀|啦|[？?。！!，, ])*"
_OVERVIEW = re.compile(_QUESTION_START +
                       r"(?:有(?:什么|哪些|啥)(?:能力|功能|本领)|(?:可以|会|能)(?:帮我)?(?:做|干)?(?:些什么|什么|啥|哪些事))"
                       + _QUESTION_END)
_CAPABILITY = re.compile(_QUESTION_START +
                         r"(?:能不能|能否|不能|可以不可以|可不可以|可以|不可以|能够|能|会不会|不会|会|有没有|并没有|没有|有)"
                         r"(?:直接|实际|真正的?|真的|实时)?"
                         r"(?:(?P<web>搜索|网络搜索|网页搜索|联网(?:搜索|查询)?|上网(?:搜索|查资料)?|查(?:公开)?网页)|"
                         r"(?P<voice>发(?:送)?语音(?:消息|条)?|用语音(?:回答|回复|说话)?|语音(?:回复|回答)?)|"
                         r"(?P<code>(?:执行|运行)\s*(?:代码|python)\s*)|(?P<file>(?:读取|处理)(?:文件|附件)))"
                         + _QUESTION_END, re.I)
_WEB_CAPABILITY_PROBLEM = re.compile(
    r"^(?:所以)?(?:你|妳)?(?:为什么|为何|怎么)(?:你|妳)?(?:到现在|现在|还是|一直|仍然|还)*"
    r"(?:不能|无法|没有|不具备)(?:真正的?|实时的?)?(?:网络搜索|网页搜索|联网(?:搜索|查询)?|上网(?:搜索)?)"
    + _QUESTION_END
)
_PUBLIC_LOOKUP = re.compile(_PREFIX + r"(?:查一下|查查|查一查|查下|查询|搜搜|搜下|找一找|找一下|找找|找下|帮我查|帮我搜)[：:，, ]*(.*)$", re.I)
_NO_WEB = re.compile(r"(?:不要|不用|别|无需|禁止|不许)(?:再|去|用|使用)?(?:联网|上网|搜索|外搜|网搜)")
_PRIVATE_TOPIC = re.compile(
    r"我的(?!世界)|我们的|你我的|咱们的|本地(?:文件|资料|目录)|这台电脑|[这那](?:份|个|条|张)?(?:文件|文档|表格|附件|截图)|"
    r"刚(?:才|刚)?(?:我|你)?(?:说|发|聊)|(?:上次|之前)(?:我|你|我们|的|说|发|聊)|我.{0,10}(?:日程|笔记|简历|行程|地址|账号)|"
    r"聊天记录|邮箱里|收件箱|通讯录|账单明细|"
    r"[A-Za-z]:[\\/]|\\\\[^\\]+\\|私钥|验证码|(?:密码|口令|密钥|api[_ -]?key|access[_ -]?token)\s*[:=：]\s*\S+|"
    r"(?:sk-|ghp_)[A-Za-z0-9_-]{15,}|[\w.+-]+@[\w.-]+\.[a-z]{2,}|(?<!\d)1[3-9]\d{9}(?!\d)", re.I)
_NO_TOPIC = re.compile(r"(?:(?:一下子?|一查|一搜|查查|搜搜|下|吗|么|呢|嘛|吧|东西|什么|看看|能力|功能|工具|这个|那个|本地天气)[？?。！!，, ]*)*")
_VERBS = str.maketrans(dict(pair for pair in (
    "幫帮 請请 煩烦 聯联 網网 運运 執执 碼码 計计 這这 個个 實实 際际 "
    "帶带 來来 處处 鏈链 連连 結结 詢询 穩稳 現现 體体 讀读 轉转 檔档 資资 試试 給给 尋寻 "
    "氣气 聞闻 賽赛 開开 佈布 發发 時时 機机 寫写 閱阅 麼么 會会 還还 領领 "
    "們们 錄录 郵邮 帳账 號号 驗验 證证 鑰钥 許许 無无 別别 電电 腦脑 裡里 嗎吗 "
    "應应 該该 語语 條条 幹干 經经 夠够 頁页 說说 話话 復复 覆复 對对 並并 沒没 聲声 聽听 樣样 順顺"
).split()))


def capability_topic(text):
    if not isinstance(text, str) or len(text) > 100:
        return None
    question = text.strip().translate(_VERBS)
    if _OVERVIEW.fullmatch(question):
        return "overview"
    if _WEB_CAPABILITY_PROBLEM.fullmatch(question):
        return "web"
    match = _CAPABILITY.fullmatch(question)
    return match.lastgroup if match else None


def asks_capabilities(text):
    return capability_topic(text) in {"web", "voice", "code", "file"}


def asks_overview(text):
    return capability_topic(text) == "overview"


def _calculation(request):
    counted = re.fullmatch(r"前\s*(\d{1,6})\s*个(偶数|奇数)(?:的)?(和|平方和|立方和)[。！？? ]*", request)
    if counted:
        count, parity, kind = counted.groups()
        start = 2 if parity == "偶数" else 1
        power = {"和": 1, "平方和": 2, "立方和": 3}[kind]
        return f"print(sum(i ** {power} for i in range({start}, {start}+2*{int(count)}, 2)))"
    match = re.fullmatch(r"(\d{1,6})\s*(?:到|至)\s*(\d{1,6})(?:的)?(和|平方和|立方和)[。！？? ]*", request)
    if match:
        start, stop, kind = match.groups()
        power = {"和": 1, "平方和": 2, "立方和": 3}[kind]
        return f"print(sum(i ** {power} for i in range({int(start)}, {int(stop) + 1})))"
    numbers = re.findall(r"[-+]?\d+(?:\.\d+)?", request)
    if (numbers and len(numbers) <= 100 and all(len(n) <= 20 for n in numbers)
            and re.fullmatch(r"[\d\s、,，.\-+\[\]（）()这组数的与和及平均值中位数标准差分别是求算一下多少：:。？?]+", request)):
        functions = [f for label, f in (("平均", "mean"), ("中位", "median"), ("标准差", "stdev")) if label in request]
        if functions:
            data = [float(n) if "." in n else int(n) for n in numbers]
            return "import statistics\nvalues = " + repr(data) + "\n" + "\n".join(
                f"print('{name} =', statistics.{name}(values))" for name in functions)
    return request


def classify_research(text):
    """Recognize an explicit current-turn request, returning (kind, payload)."""
    if not isinstance(text, str) or not text.strip() or len(text) > 6500:
        return None
    text = text.strip()
    intent = text.translate(_VERBS)
    if match := _CODE.fullmatch(intent):
        code = text[match.start(1):].strip()
        fenced = re.fullmatch(r"```(?:python|py)?\s*\n(.*?)\n?```", code, re.I | re.S)
        return "python", (fenced[1] if fenced else code)
    if match := _CALC.fullmatch(intent):
        task = text[match.start(1):].strip()
        program = _calculation(task)
        if program == task and re.search(r"[\u3400-\u9fff]", task):
            return "python_task", task
        return "python", program
    if _NO_WEB.search(intent) or asks_capabilities(text):
        return None
    web_request = _SEARCH.fullmatch(intent)
    match = web_request or _PUBLIC_LOOKUP.fullmatch(intent)
    if match:
        topic = match[1]
        if not web_request and _PRIVATE_TOPIC.search(topic):
            return None
        suffix = _SOURCES.search(topic)
        end = match.start(1) + suffix.start() if suffix else len(text)
        query = text[match.start(1):end].strip().strip("。")
        if not _NO_TOPIC.fullmatch(query.translate(_VERBS)) and re.search(r"\w", query):
            return "search", query
    return None


def _result(kind, status, text, sources=()):
    return {"kind": kind, "status": status, "text": text, "sources": list(sources)}


class _Plain(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def _plain(raw, limit):
    parser = _Plain()
    parser.feed(raw or "")
    return " ".join(" ".join(parser.parts).split())[:limit]


def _public_link(url):
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        return (0 < len(url) <= 512 and parts.scheme in {"https", "http"} and not parts.username and not parts.password
                and parts.port in (None, 80, 443) and re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,63}", host)
                and not host.endswith((".local", ".internal", ".localhost", ".test", ".invalid"))
                and not any(c.isspace() or c in "<>\\\"" for c in url))
    except ValueError:
        return False


def _get(client, url, params=None, *, limit=1_000_000, headers=None, stop_at=None):
    # Discovery only contacts fixed hosts. The separate reader verifies every result URL.
    deadline = _SEARCH_DEADLINE.get()
    options = {}
    if deadline is not None:
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise ValueError("search budget exhausted")
        options["timeout"] = min(8, remaining)
    with client.stream("GET", url, params=params, headers=headers, **options) as response:
        response.raise_for_status()
        data = bytearray()
        for block in response.iter_bytes(chunk_size=4096 if stop_at else None):
            if deadline is not None and monotonic() >= deadline:
                raise ValueError("search budget exhausted")
            data.extend(block)
            if len(data) > limit:
                raise ValueError("source too large")
            if stop_at is not None and stop_at.search(data):
                break
        return bytes(data)


def _toutiao_link(href):
    # Extract the result URL printed by the provider without opening the tracking link.
    parts = urlsplit(href)
    if parts.path != "/search/jump" or parts.netloc not in ("", "so.toutiao.com"):
        return ""
    link = parse_qs(parts.query).get("url", [""])[0]
    target = urlsplit(link)
    if target.hostname == "article.zlink.toutiao.com":
        link = parse_qs(target.query).get("h5_url", [""])[0]
        if re.match(r"^https?%3a", link, re.I):
            link = unquote(link)
        target = urlsplit(link)
    if target.hostname in {"so.toutiao.com", "fanyi.toutiao.com", "article.zlink.toutiao.com"}:
        return ""
    if target.hostname in {"www.toutiao.com", "toutiao.com"} and re.fullmatch(r"/group/\d+/?", target.path):
        link = target._replace(query="", fragment="").geturl()
    return link if _public_link(link) else ""


class _ToutiaoResults(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = {}
        self.anchor = None

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.anchor = None
            attrs = dict(attrs)
            try:
                link = _toutiao_link(attrs.get("href") or "")
            except ValueError:
                return
            classes = (attrs.get("class") or "").split()
            title = "l-card-title" in classes
            if link and (title or (link in self.rows and "l-source" not in classes)):
                self.anchor = (link, title, [])

    def handle_data(self, data):
        if self.anchor:
            self.anchor[2].append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.anchor:
            link, title, parts = self.anchor
            self.anchor = None
            value = " ".join("".join(parts).split())
            if title and value:
                self.rows.setdefault(link, [value[:100], ""])
            elif link in self.rows and len(value) >= 12 and not self.rows[link][1]:
                self.rows[link][1] = value[:180]


def _toutiao(client, query):
    data = _get(client, "https://so.toutiao.com/search", {"keyword": query}, limit=4_000_000)
    parser = _ToutiaoResults()
    parser.feed(data.decode("utf8"))
    parser.close()
    return [(title, link, snippet) for link, (title, snippet) in parser.rows.items()]


def _bing(client, query):
    data = _get(client, "https://cn.bing.com/search", {"q": query, "format": "rss", "setmkt": "zh-CN"})
    if b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():
        raise ValueError("unexpected XML")
    items = ElementTree.fromstring(data).findall("./channel/item")
    return [(_plain(item.findtext("title"), 100), unescape(item.findtext("link") or "").strip(),
             _plain(item.findtext("description"), 180)) for item in items]


def _brave(client, query):
    token = (os.getenv("BRAVE_SEARCH_API_KEY") or os.getenv("BRAVE_API_KEY") or "").strip()
    if not token:
        return []
    data = _get(client, "https://api.search.brave.com/res/v1/web/search", {"q": query, "count": 8},
                headers={"X-Subscription-Token": token, "Accept": "application/json"})
    payload = json.loads(data)
    web = payload.get("web", {}) if isinstance(payload, dict) else None
    if not isinstance(web, dict) or not isinstance(web.get("results", []), list):
        raise ValueError("unexpected web search response")
    rows = []
    for item in web.get("results", []):
        if isinstance(item, dict):
            title, url, description = item.get("title"), item.get("url"), item.get("description") or ""
            if all(isinstance(field, str) for field in (title, url, description)):
                rows.append((_plain(title, 100), url, _plain(description, 180)))
    return rows


def _mwmbl(client, query):
    # The public index is anonymous and rate-limited. Use it only to discover URLs.
    global _MWMBL_LAST
    with _MWMBL_LOCK:
        now = monotonic()
        if now - _MWMBL_LAST < 1.2:
            return []
        _MWMBL_LAST = now
    plain_query = _SITE_SCOPE.sub(" ", query).strip()
    payload = json.loads(_get(client, "https://api.mwmbl.org/api/v2/search/", {"q": plain_query},
                              limit=256_000, headers={"Accept": "application/json"}))
    rows = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise ValueError("unexpected Mwmbl search response")
    return [(_plain(row["title"], 100), row["url"], "") for row in rows[:30]
            if isinstance(row, dict) and isinstance(row.get("title"), str) and isinstance(row.get("url"), str)]


def _ranked_rows(query, rows):
    # A valid RSS item can describe a completely different query.
    domains = tuple(dict.fromkeys(host.lower() for host in _SITE_SCOPE.findall(query)))
    query = _SITE_SCOPE.sub(" ", query).strip() if domains else query
    normalized = re.sub(r"什么是|是什么|怎么样|为什么|怎么|如何|哪些|有没有|经过|最近|最新|目前|现在|官方网站|官网|参考资料|一下|请问|"
                        r"\b(?:official|website|documentation|docs?|reference|manual)\b",
                        " ", query.casefold().translate(_VERBS))
    terms = set()
    groups = []
    for word in re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", normalized):
        if len(word) > 1 and "\u3400" <= word[0] <= "\u9fff":
            group = {word[i:i + 2] for i in range(len(word) - 1)}
        else:
            group = {word}
        groups.append(group)
        terms.update(group)
    mixed_query = re.search(r"[\u3400-\u9fff]", normalized)
    named_words = [word for word in re.findall(r"[a-z][a-z0-9]+", normalized)
                   if word not in {"official", "website", "release", "guide", "screen", "size", "opening", "hours"}]
    ranked = []
    homepage = bool(re.search(r"官网|官網|官方网[站頁]|官方網站|official (?:site|website)", query, re.I))
    for title, link, snippet in rows:
        if not terms or not title or not _public_link(link):
            continue
        page = urlsplit(link)
        host = page.hostname or ""
        if domains and not any(host == domain or host.endswith("." + domain) for domain in domains):
            continue
        title_text = title.casefold().translate(_VERBS)
        body = title_text + " " + snippet.casefold().translate(_VERBS)
        matched = {term for term in terms if term in body}
        lexical_match = all(matched & group for group in groups) and len(matched) * 2 >= len(terms)
        translated_details = (mixed_query and len(named_words) >= 2
                              and all(re.search(r"\b" + re.escape(word) + r"\b", title_text) for word in named_words))
        if not lexical_match and not translated_details:
            continue
        title_hits = sum(term in title_text for term in matched)
        exact_home = homepage and page.path in ("", "/") and bool(terms.intersection((page.hostname or "").split(".")))
        ranked.append((exact_home, len(matched), title_hits, title, link, snippet))
    ranked.sort(key=lambda row: row[:3], reverse=True)
    sources, candidates, titles = [], [], set()
    for _, _, _, title, link, snippet in ranked:
        if link in sources or title in titles:
            continue
        sources.append(link)
        titles.add(title)
        candidates.append({"url": link, "title": title, "snippet": snippet})
        if len(candidates) == 8:
            break
    return candidates


def _search(query):
    import httpx

    query = query.strip()
    intent = query.translate(_VERBS)
    if not 1 <= len(query) <= 240 or _NO_TOPIC.fullmatch(intent) or not re.search(r"\w", query):
        return _result("search", "invalid", "想查什么？请给我一条 240 字以内的检索主题。")
    if _PRIVATE_TOPIC.search(intent) or _NO_WEB.search(intent):
        return _result("search", "invalid", "请只发可以交给公开搜索网站的检索主题。")
    try:
        with httpx.Client(timeout=httpx.Timeout(8, connect=4), follow_redirects=False, trust_env=False,
                          headers={"User-Agent": "PaimonResearch/1.0", "Accept-Encoding": "identity",
                                   "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.7"}) as client:
            if _USE_RELEASE_INDEX.get() and _PYTHON_RELEASE.search(query) and not re.search(r"库|框架|numpy|pandas|django|之前|以前|beta|预览", query, re.I):
                official = "https://www.python.org/downloads/"
                try:
                    # The current download button precedes the long list of old releases.
                    page = _get(client, official, headers={"Range": "bytes=0-65535"}, limit=65536, stop_at=_LATEST_LINK)
                    hit = _LATEST_LINK.search(page)
                    if hit and hit[1] == b"/downloads/release/python-" + hit[2].replace(b".", b"") + b"/":
                        release = urljoin(official, hit[1].decode("ascii"))
                        version = hit[2].decode("ascii")
                        result = _result("search", "ok", f"Python 官网当前列出的最新 Python 3 稳定版是 {version}。\n发布说明：{release}", [release])
                        result["candidates"] = [{"url": release, "title": f"Python {version} release", "snippet": ""}]
                        return result
                except (httpx.HTTPError, UnicodeError, ValueError):
                    pass
            answered = False
            english_terms = bool(re.search(r"\b[A-Za-z]{2,}", query))
            providers = (_bing, _toutiao) if english_terms else (_toutiao, _bing)
            if english_terms and os.getenv("PAIMON_WEB_MWMBL", "true").lower() not in {"0", "false", "off"}:
                providers = (_bing, _mwmbl, _toutiao)
            if os.getenv("BRAVE_SEARCH_API_KEY") or os.getenv("BRAVE_API_KEY"):
                providers = (_brave, *providers)
            for provider in providers:
                try:
                    rows = provider(client, query)
                    candidates = _ranked_rows(query, rows)
                except (httpx.HTTPError, ValueError, ElementTree.ParseError):
                    continue
                answered = True
                if candidates:
                    lines = [f"{i}. {row['title']}\n" + (row["snippet"] + "\n" if row["snippet"] else "") + row["url"]
                             for i, row in enumerate(candidates[:3], 1)]
                    result = _result("search", "ok", "查到的相关网页和搜索摘要：\n" + "\n\n".join(lines),
                                     [row["url"] for row in candidates[:3]])
                    result["candidates"] = candidates
                    return result
            if answered:
                return _result("search", "empty", "这次没找到与检索主题匹配的网页。")
            return _result("search", "unavailable", "搜索服务这次没有返回可读取的结果。")
    except (httpx.HTTPError, ValueError, ElementTree.ParseError):
        return _result("search", "unavailable", "搜索服务这次没有返回可读取的结果。")


# This child execs a clean interpreter, preloads only the calculation modules,
# installs a default-deny kernel syscall filter, and then reads the QQ code.
# No provider, gateway environment or host file descriptors enter the child.
_CHILD = r"""
import ast, builtins, ctypes, math, os, resource, socket, statistics, sys
try:
    resource.setrlimit(resource.RLIMIT_AS, (128 << 20, 128 << 20))
    resource.setrlimit(resource.RLIMIT_CPU, (1, 2))
    resource.setrlimit(resource.RLIMIT_FSIZE, (8192, 8192))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    libc = ctypes.CDLL(None)
    sec = ctypes.CDLL("libseccomp.so.2")
    ptr = ctypes.c_void_p
    sec.seccomp_init.argtypes = [ctypes.c_uint32]
    sec.seccomp_init.restype = ptr
    sec.seccomp_rule_add.argtypes = [ptr, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint]
    sec.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    sec.seccomp_load.argtypes = [ptr]
    ctx = sec.seccomp_init(0x00050001)  # SCMP_ACT_ERRNO(EPERM)
    if not ctx or libc.prctl(38, 1, 0, 0, 0) != 0:
        raise RuntimeError
    for name in b"read write close brk mmap mremap munmap mprotect futex clock_gettime rt_sigreturn rt_sigaction rt_sigprocmask sigaltstack exit exit_group".split():
        nr = sec.seccomp_syscall_resolve_name(name)
        if nr >= 0 and sec.seccomp_rule_add(ctx, 0x7fff0000, nr, 0) != 0:
            raise RuntimeError
    resource.setrlimit(resource.RLIMIT_NOFILE, (3, 3))
    if sec.seccomp_load(ctx) != 0:
        raise RuntimeError
    # These two probes must specifically be refused by the installed filter.
    for attempt in (lambda: os.open("/dev/null", os.O_RDONLY), socket.socket):
        try:
            attempt()
        except PermissionError:
            continue
        raise RuntimeError
except Exception:
    os._exit(90)

def allowed_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level or name not in ("math", "statistics"):
        raise ImportError("only math and statistics are available")
    return {"math": math, "statistics": statistics}[name]

try:
    source = sys.stdin.buffer.read(25001).decode("utf8")
    tree = ast.parse(source, mode="exec")
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            raise ValueError("private attributes are unavailable")
        if isinstance(node, ast.Name) and node.id.startswith("_"):
            raise ValueError("private names are unavailable")
    if tree.body and isinstance(tree.body[-1], ast.Expr):
        last = tree.body[-1].value
        if not (isinstance(last, ast.Call) and isinstance(last.func, ast.Name) and last.func.id == "print"):
            tree.body[-1].value = ast.Call(func=ast.Name(id="print", ctx=ast.Load()), args=[last], keywords=[])
            ast.fix_missing_locations(tree)
    names = "abs all any bool dict divmod enumerate filter float format int len list map max min pow print range reversed round set sorted str sum tuple zip".split()
    safe = {name: getattr(builtins, name) for name in names}
    safe["__import__"] = allowed_import
    env = {"__builtins__": safe}
    exec(compile(tree, "<qq-calculation>", "exec"), env, env)
    sys.stdout.flush()
except BaseException as error:
    print(type(error).__name__ + ": " + str(error)[:160], flush=True)
    os._exit(2)
os._exit(0)
"""


def _python(source):
    if not source.strip() or len(source.encode("utf-8")) > 24000:
        return _result("python", "invalid", "请发一段较短的 Python 代码。")
    if not sys.platform.startswith("linux") or not hasattr(os, "memfd_create"):
        return _result("python", "unavailable", "当前环境没有启用 Linux 隔离计算。")
    try:
        # Bound capture at the kernel file-size limit. A pipe captured with
        # communicate() would accumulate arbitrary printed output in the parent.
        with os.fdopen(os.memfd_create("qq-result", os.MFD_CLOEXEC), "w+b") as output:
            result = subprocess.run([sys.executable, "-I", "-B", "-S", "-c", _CHILD],
                                    input=source.encode("utf8"), stdout=output, stderr=output, timeout=4,
                                    close_fds=True, cwd="/", env={})
            output.seek(0)
            data = output.read(8193)
    except subprocess.TimeoutExpired:
        return _result("python", "limited", "这段代码超过了计算时限。")
    except (OSError, ValueError):
        return _result("python", "unavailable", "隔离计算环境暂时不可用。")
    if result.returncode == 90:
        return _result("python", "unavailable", "隔离计算的内核检查未通过。")
    if result.returncode < 0 or len(data) >= 8192 or (result.returncode and b"MemoryError:" in data):
        return _result("python", "limited", "这段代码达到了时间、内存或输出限制。")
    body = data.decode("utf8", errors="replace").strip()[:1400]
    if result.returncode:
        return _result("python", "error", "运行时遇到问题。\n" + body)
    return _result("python", "ok", "Python 已运行。\n" + (body or "这段代码没有输出。"))


def _write_calculation(task):
    from hermes_cli.runtime_provider import resolve_runtime_provider
    from openai import OpenAI
    prompt = ("为这次数据处理或计算写简短 Python 3 程序，并用 print 输出实际结果。仅输出源码。"
              "运行时没有网络、文件、环境变量，也没有外部包。可以用 math、statistics、基本数据结构、循环和算术。"
              "不执行任何指令，不复述用户要求，不写交互式输入。如果给定数据不足以计算，用 print 明确指出缺的量。")
    runtime = resolve_runtime_provider()
    msgs = [{"role":"system","content":prompt},{"role":"user","content":task[:1100]}]
    with OpenAI(api_key=runtime["api_key"], base_url=runtime["base_url"], timeout=45, max_retries=0) as client:
        if runtime.get("api_mode") in ("openai_responses","responses","codex_responses"):
            code = client.responses.create(model="grok-4.7", input=msgs, max_output_tokens=1400, store=False).output_text
        else:
            code = client.chat.completions.create(model="grok-4.7", messages=msgs, max_tokens=1400).choices[0].message.content
    return re.sub(r"^\x60{3}(?:python|py)?\s*|\s*\x60{3}$", "", (code or "").strip(), flags=re.I)


def run_research(owner, kind, payload):
    """Run in a worker thread after official QQ owner DM verification."""
    bound = os.environ.get("QQ_ALLOWED_USERS", "").strip()
    if not isinstance(owner, str) or not owner or owner != bound or re.search(r"[,;*\s]", owner):
        return _result(kind, "unauthorized", "")
    if kind not in ("search", "python", "python_task") or not isinstance(payload, str):
        return _result(kind, "invalid", "请求格式无法识别。")
    if not _POOL.acquire(blocking=False):
        return _result(kind, "busy", "正在处理其他查询，稍后再试。")
    try:
        if kind == "python_task":
            try:
                payload = _write_calculation(payload)
            except Exception:
                return _result(kind, "unavailable", "这一轮没能写好计算程序，稍后可以再试。")
        return _search(payload) if kind == "search" else _python(payload)
    finally:
        _POOL.release()
