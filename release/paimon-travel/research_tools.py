"""On-demand web research and Linux-kernel-isolated CPython for a bound QQ DM."""

from html import unescape
from html.parser import HTMLParser
import json
import os
import re
import subprocess
import sys
from threading import BoundedSemaphore
from urllib.parse import parse_qs, unquote, urljoin, urlsplit
from xml.etree import ElementTree


_PREFIX = r"^(?:小?派蒙[，,！! ]*)?(?:(?:请你|请|麻烦你|麻烦|帮我|帮忙|你能不能|你能|你可以|能不能|能否|可以|实际|直接)\s*)*"
_SEARCH = re.compile(_PREFIX + r"(?:联网(?:搜索|查找|查询|搜一搜|搜搜|搜|查一查|查查|查|看看)?|(?:上网|在网上|到网上|网上)(?:搜索|查找|查询|搜一搜|搜搜|搜|查一查|查查|查|看看)|网搜|搜索|搜一搜|搜一下)\s*(?:一下子|一下|下)?[：:，, ]*(.*)$", re.I)
_CODE = re.compile(_PREFIX + r"(?:运行|跑|执行)(?:一[下遍]|一下子|下)?(?:这段|下面这段|下面的|这份)?\s*(?:Python(?:\s*代码|\s*程序)?|代码(?=\s*[：:\n]\s*`{3}python))\s*[：:\n]\s*(.+)$", re.I | re.S)
_CALC = re.compile(_PREFIX + r"用\s*Python\s*(?:帮我)?(?:计算|算一算|算)(?:一下)?[：:,， ]*(.+)$", re.I)
_SOURCES = re.compile(r"[，,、 ]*(?:请)?(?:带(?:上)?|给(?:出)?|附(?:上)?|提供)(?:可靠|官方|可核查的)?(?:来源|出处)(?:链接|连结)?[！!。.?？ ]*$")
_PYTHON_RELEASE = re.compile(r"python\s*(?:3\s*)?(?:的)?(?:现在|目前|最新|最近|刚刚|发布|推出|稳定|正式|的|\s){0,16}版"
                             r"|(?:最新|最近)(?:发布的|的)?\s*python\s*(?:3\s*)?(?:稳定|正式)?版", re.I)
_POOL = BoundedSemaphore(2)
_OVERVIEW = re.compile(r"(?:小?派蒙[，, ]*)?(?:你|妳)(?:现在|目前|都|还)*"
                       r"(?:有(?:什么|哪些)(?:能力|功能|本领)|(?:会|能)(?:做|帮我做)?(?:什么|哪些事|些什么))"
                       r"(?:呢|呀|啊|[？?。！! ])*")
_CAPABILITY = re.compile(r"(?:小?派蒙[，, ]*)?(?:所以)?(?:你|妳)(?:现在|現在|到底|真的|是不是|怎么|怎麼|原来|原來)*"
                         r"(?:不能|能不能|可以|不可以|能|会不会|会|不會|會|有没有|有沒有|并没有|並沒有|沒有|没有)"
                         r"(?:直接|实际|真正的?|真的|实时)?(?:搜索|联网(?:搜索)?|上网(?:搜索)?|执行代码|运行代码|运行python|读取文件|处理文件)"
                         r"(?:的?(?:能力|功能|工具))?(?:是|了|吗|嗎|么|麼|啊|呢|吧|嘛|呀|啦|[？?。！! ])*", re.I)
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
    "們们 錄录 郵邮 帳账 號号 驗验 證证 鑰钥 許许 無无 別别 電电 腦脑 裡里 嗎吗"
).split()))


def asks_capabilities(text):
    return isinstance(text, str) and bool(_CAPABILITY.fullmatch(text.strip().translate(_VERBS)))


def asks_overview(text):
    return isinstance(text, str) and bool(_OVERVIEW.fullmatch(text.strip().translate(_VERBS)))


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


def _get(client, url, params=None, *, limit=1_000_000, headers=None):
    # Source hosts are fixed; result URLs are for the traveler to open.
    with client.stream("GET", url, params=params, headers=headers) as response:
        response.raise_for_status()
        data = bytearray()
        for block in response.iter_bytes():
            data.extend(block)
            if len(data) > limit:
                raise ValueError("source too large")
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
    data = _get(client, "https://www.bing.com/search", {"q": query, "format": "rss", "setmkt": "zh-CN"})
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


def _ranked_rows(query, rows):
    # A valid RSS item can describe a completely different query.
    normalized = re.sub(r"什么是|是什么|怎么样|为什么|怎么|如何|哪些|有没有|经过|最近|最新|目前|现在|官方网站|官网|一下|请问",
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
    ranked = []
    homepage = bool(re.search(r"官网|官網|官方网[站頁]|官方網站|official (?:site|website)", query, re.I))
    for title, link, snippet in rows:
        if not terms or not title or not _public_link(link):
            continue
        title_text = title.casefold().translate(_VERBS)
        body = title_text + " " + snippet.casefold().translate(_VERBS)
        matched = {term for term in terms if term in body}
        if not all(matched & group for group in groups) or len(matched) * 2 < len(terms):
            continue
        title_hits = sum(term in title_text for term in matched)
        page = urlsplit(link)
        exact_home = homepage and page.path in ("", "/") and bool(terms.intersection((page.hostname or "").split(".")))
        ranked.append((exact_home, len(matched), title_hits, title, link, snippet))
    ranked.sort(key=lambda row: row[:3], reverse=True)
    sources, lines, titles = [], [], set()
    for _, _, _, title, link, snippet in ranked:
        if link in sources or title in titles:
            continue
        sources.append(link)
        titles.add(title)
        lines.append(f"{len(lines) + 1}. {title}\n" + (snippet + "\n" if snippet and snippet != title else "") + link)
        if len(lines) == 3:
            break
    return sources, lines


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
            if _PYTHON_RELEASE.search(query) and not re.search(r"库|框架|numpy|pandas|django|之前|以前|beta|预览", query, re.I):
                official = "https://www.python.org/downloads/windows/"
                try:
                    page = _get(client, official).decode("utf8")
                    hit = re.search(r'<a\s+href="(/downloads/release/python-\d+/)">Latest Python 3 Release - Python (\d+\.\d+\.\d+)</a>', page)
                    if hit:
                        release = urljoin(official, hit[1])
                        return _result("search", "ok", f"Python 官网当前列出的最新 Python 3 稳定版是 {hit[2]}。\n发布说明：{release}", [release])
                except (httpx.HTTPError, UnicodeError, ValueError):
                    pass
            answered = False
            providers = (_toutiao, _bing)
            if os.getenv("BRAVE_SEARCH_API_KEY") or os.getenv("BRAVE_API_KEY"):
                providers = (_brave, *providers)
            for provider in providers:
                try:
                    rows = provider(client, query)
                    sources, lines = _ranked_rows(query, rows)
                except (httpx.HTTPError, ValueError, ElementTree.ParseError):
                    continue
                answered = True
                if lines:
                    return _result("search", "ok", "查到的相关网页和搜索摘要：\n" + "\n\n".join(lines), sources)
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
