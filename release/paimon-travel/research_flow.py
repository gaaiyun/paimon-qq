"""Find public evidence and read the best available sources in one bounded operation."""

from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date
from functools import partial
import re
from threading import BoundedSemaphore
from time import monotonic
from urllib.parse import urlsplit

from . import public_pages, research_tools


_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="paimon-public")
_SLOTS = BoundedSemaphore(4)
_TOTAL = 24
_SEARCH_TIME = 8
_READ_TIME = 8
_SUBJECT = re.compile(r"官网|原文|官方|公开资料|来源|文档|发布说明|英文原句|official|source", re.I)
_PRIVATE = re.compile(r"(?:我|咱们|我们|本人)的(?:地址|电话|简历|文件|附件|日历|行程|资料|笔记)|"
                      r"(?:之前|刚才|上次|上传)的(?:对话|聊天|文件|附件)|(?:密码|私钥|验证码|聊天记录|身份证)|"
                      r"(?<![\w])(?:sk-|ghp_|Bearer )[\w-]{8,}|\b[A-Z]:[\\/]", re.I)
_COMMAND = re.compile(r"^(?:小?派蒙[，,！! ]*)?(?:(?:麻烦你?|请你?|能不能|能否|能(?=查|搜|联网|上网)|你帮我|帮我|帮忙|可以|直接)\s*)*"
                      r"(?:(?:联网|上网|网上)\s*)?(?:帮我)?(?:查一下|查一查|查查|查下|查询|搜索|搜一下|搜搜|查|搜|(?:核对|核实)(?:一下)?)\s*[，,]?\s*")
_PROCEDURE = re.compile(r"^(?:(?:请|帮我|麻烦|再|按照?|从|用|去|到|看下|看看|读一下|读读|找一下|给我|给出|给|附上|提供|贴出|把)\s*)*"
                        r"(?:这个)?(?:官方网站|官网|官方页面|原文|来源|链接|出处|网页|页面|英文原句|发布说明)(?:怎么写的?|怎么说的?|怎么介绍的?|核实|核对|确认|查证|链接|页面|网址|地址|来源|出处|原文|呢|吧|。|\s)*$")
_TAIL = re.compile(r"(?:按(?:照)?原文(?:核实|核对|确认)|(?:官网|官方(?:网站|页面))?(?:怎么写的?|怎么介绍的?|怎么说的?)|"
                   r"(?:请|麻烦|帮我)?(?:给我|给出|附上|提供|贴出)(?:原文|官方|来源|网页|页面|链接|网址|出处|英文原句)+|"
                   r"(?:是(?:什么|哪个)项目|是什么|有哪些|是多少|是哪个|都有哪些|呢|吗))[？?。！!\s]*$")


def search_query(text):
    """Keep the named topic and factual terms, removing conversational search instructions."""
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 350:
        return ""
    original = text.strip().translate(research_tools._VERBS)
    if (research_tools._PRIVATE_TOPIC.search(original) or research_tools._NO_WEB.search(original)
            or _PRIVATE.search(original) or "://" in original):
        return ""
    text = _COMMAND.sub("", original)
    if _SUBJECT.search(text):
        concise = re.sub(r"官方网站|官网|官方|自我介绍|项目介绍|项目简介|项目概况|产品介绍|产品简介|介绍|简介|是什么"
                         r"|\b(?:official|website|description|about|introduction|project|or)\b", " ", text, flags=re.I).strip()
        if re.fullmatch(r"[A-Za-z][A-Za-z0-9+#.-]{1,48}", concise):
            return concise + " 官网"
    names = list(dict.fromkeys(re.findall(r"(?<![A-Za-z0-9])[A-Za-z][A-Za-z0-9.+#-]{1,48}", text)))
    if len(names) == 1 and re.search(r"(?:官网|官方网站).{0,6}(?:怎么|怎样|如何)(?:介绍|描述)(?:这[个款套项]|自己|自身|[，,。？！?]|$)"
                                      r"|是什么(?:项目|产品|软件|数据库)[，,。？！?]", text):
        return names[0] + (" 官网" if _SUBJECT.search(original) else "")
    pieces = []
    for phrase in re.split(r"[，,。！？?!；;\n]+", text):
        phrase = phrase.strip()
        if re.fullmatch(r"(?:也|再|顺便)?把(?:官方|原文|网页|来源)?(?:出处|链接|网址|来源|地址)(?:也|都|一并|一起)?(?:贴|发|给){1,2}我", phrase):
            continue
        phrase = re.sub(r"(?:给我|给出|提供|附上|贴出|给)(?:一[个条份段]|能|可|以|供|我|用来|自己|核对|核实|核查|查证|验证|查阅|的|具体|对应|相关|英文|官方|网页|原文|页面|出处|来源|链接|网址|地址|\s)+$", "", phrase).strip()
        if not phrase or _PROCEDURE.fullmatch(phrase):
            continue
        if pieces and re.match(r"^(?:(?:帮我|麻烦|请你?|再)\s*)?(?:看看|看下|读(?:一下)?|给我|附上)", phrase) and _SUBJECT.search(phrase):
            continue
        phrase = re.sub(r"^(?:(?:请|帮我|麻烦你?|再)?(?:按(?:照)?(?:官网|官方|原文|来源)?(?:核实|确认|核对)|看看|核对|核实)\s*)+", "", phrase)
        phrase = _TAIL.sub("", phrase).strip()
        phrase = re.sub(r"(?:官方网站|官网|官方页面)(?:上)?(?:怎么|如何)(?:写|介绍|说明|描述)", " ", phrase)
        phrase = re.sub(r"(?:官方网站|官网|官方)\s*(?:现在|目前|当前)?\s*(?:推荐|列出|公布|发布)(?:了|的)?", " ", phrase)
        phrase = re.sub(r"(?:开放|开馆|入馆)(?:与|和|及)(?:闭馆|关门)时间", "开放时间", phrase)
        phrase = re.sub(r"的(?:官方网站|官网)|(?:官方网站|官网)的", " ", phrase)
        phrase = re.sub(r"(?<=[\u3400-\u9fff])的(?=[\u3400-\u9fff])", " ", phrase)
        if phrase:
            pieces.append(phrase)
    query = " ".join(pieces).strip(" 的，。")
    if not query or re.fullmatch(r"(?:这[个些]?|那[个些]?|刚才|上次|第一[个条]|原文|官网|查一下|看看|来源|链接|官方|一下|\s)+", query):
        return ""
    # Keep a named product and its intended release channel together.
    query = re.sub(r"(?:最近|最新|当前)\s*([a-z][\w.+-]*)\s*(?:官方)?(?:发布)?\s*(?:的)?\s*(稳定版|正式版)", r"\1 最新\2", query, flags=re.I)
    query = re.sub(r"([a-z][\w.+-]*)\s*(?:官网)?\s*(?:现在|目前)?\s*(?:最新|最近|当前)\s*(?:发布)?\s*(?:的)?\s*(稳定版|正式版)", r"\1 最新\2", query, flags=re.I)
    if _SUBJECT.search(original) and "官网" in original and "官网" not in query:
        query += " 官网"
    return " ".join(query.split()) if 1 <= len(query) <= 240 else ""


# These names and domains identify publishers, never a factual answer. The project
# help directory explicitly links its community's beginners' guide. Other topics
# receive the same ranking and secondary search without a configured publisher.
_PUBLISHERS = (
    (("故宫博物院", "北京故宫博物院"), "dpm.org.cn"),
    (("python",), "python.org"),
    (("openstreetmap",), "openstreetmap.org"),
    (("任天堂", "nintendo"), "nintendo.com"),
    (("东京国立博物馆", "東京国立博物館", "tokyo national museum"), "tnm.jp"),
    (("中国国家博物馆",), "chnmuseum.cn"),
    (("git",), "git-scm.com"),
    (("docker",), "docs.docker.com"),
    (("duckdb",), "duckdb.org"),
    (("nasa",), "nasa.gov"),
)
_OFFICIAL_PAGES = {
    "dpm.org.cn": ("故宫博物院导览", "https://www.dpm.org.cn/Visit.html", r"参观|导览|开放|开馆|闭馆|门票|时间|旅游"),
    "openstreetmap.org": ("OpenStreetMap", "https://www.openstreetmap.org/", r"."),
    "python.org": ("Python Downloads", "https://www.python.org/downloads/", r"发布|稳定版|正式版|预览版|测试版|最新版本|下载|\brelease\b|\bdownloads?\b"),
    "chnmuseum.cn": ("中国国家博物馆参观服务", "https://www.chnmuseum.cn/cg/", r"参观|开放|[开闭]馆|入馆|门票|时间"),
}
_GIT_COMMAND = re.compile(r"\bgit\s+(?!git\b)([a-z][a-z0-9-]{0,27})\b", re.I)
_DIRECTORIES = {
    "openstreetmap.org": (
        ("https://www.openstreetmap.org/about", "OpenStreetMap Foundation – FAQ",
         "https://osmfoundation.org/wiki/FAQ", "institution"),
        ("https://www.openstreetmap.org/help", "OpenStreetMap Wiki – Beginners' guide",
         "https://wiki.openstreetmap.org/wiki/Beginners%27_guide", "reference"),
    ),
}
_GUIDE = re.compile(r"导览|指南|开放参观|参观须知|访客指南|opening hours|visitor|\bvisit\b|/about(?:[/._-]|$)", re.I)
_HISTORICAL = re.compile(r"(?<!\d)(20\d{2})(?:\s*年|[-/])")
_AGGREGATE = re.compile(r"权重|站长工具|站点查询|网站排名|SEO|domains? for sale", re.I)
_INTERSTITIAL = re.compile(r"(?:checking your browser|verify (?:that )?you are human|enable javascript and cookies to continue|"
                           r"just a moment\.\.\.|安全验证|请完成验证后继续|请开启JavaScript后再访问)", re.I)


def _publisher_domains(query):
    for names, domain in _PUBLISHERS:
        if any(
                re.search((r"(?<![\u3400-\u9fff])" if re.search(r"[\u3400-\u9fff]", name) else r"(?<![a-z0-9])")
                          + re.escape(name) + r"(?![a-z0-9])", query, re.I) for name in names):
            yield domain


def _publisher(query, url):
    host = urlsplit(url).hostname or ""
    return next((domain for domain in _publisher_domains(query) if host == domain or host.endswith("." + domain)), "")


def _official_guides(query):
    domains = set(_publisher_domains(query))
    for domain, (title, url, scope) in _OFFICIAL_PAGES.items():
        if domain in domains and re.search(scope, query, re.I):
            yield _source(query, {"url": url, "title": title, "snippet": ""})
    if ("python.org" in domains and re.search(r"\blist\b", query, re.I)
            and re.search(r"\b(?:append|extend|insert|remove|pop|index|count|sort|reverse|copy|clear)\b", query, re.I)):
        yield _source(query, {"url": "https://docs.python.org/3/tutorial/datastructures.html#more-on-lists",
                              "title": "Python · More on Lists", "snippet": ""})
    if "git-scm.com" in domains and _SUBJECT.search(query):
        commands = list(dict.fromkeys(word.lower() for word in _GIT_COMMAND.findall(query)))[:2]
        for command in commands:
            yield _source(query, {"url": f"https://git-scm.com/docs/git-{command}", "title": f"git {command}", "snippet": ""})


def _source(query, item):
    url = item["url"]
    host = urlsplit(url).hostname
    domain = _publisher(query, url)
    source_type, basis = "web", "公开搜索结果，发布方归属未核实"
    if domain:
        source_type, basis = "publisher", "主题与已核实的发布方域名 " + domain + " 一致"
        if host.startswith("wiki."):
            source_type, basis = "reference", "发布方域下的社区 Wiki，内容由社区维护"
    elif re.search(r"\.(?:gov|edu)(?:\.[a-z]{2})?$|\.ac\.(?:uk|jp|nz|kr)$", host):
        source_type, basis = "institution", "政府或教育机构域名 " + host
    elif host.endswith(".wikipedia.org") or host in {"wikipedia.org", "britannica.com", "www.britannica.com"}:
        source_type, basis = "reference", "百科参考资料"
    elif any(host == domain or host.endswith("." + domain) for domain in re.findall(
            r"(?<![\w.])(?:[a-z0-9-]+\.)+[a-z]{2,63}(?![\w.])", query.casefold())):
        source_type, basis = "provided", "与用户本轮指定的域名一致"
    else:
        # Only use a brand match as a ranking signal. Similar names can have different owners.
        labels = host.removeprefix("www.").split(".")
        if len(labels) == 2 and labels[0] in re.findall(r"[a-z0-9-]+", query.casefold()):
            source_type, basis = "publisher_candidate", "检索主题与主域名称吻合，机构归属未独立核实"
    return dict(item, source_type=source_type, source_basis=basis)


def _candidates(data, query):
    rows = data.get("candidates") or [{"url": url} for url in data.get("sources", ())]
    candidates = {}
    for row in rows:
        url = row.get("url") if isinstance(row, dict) else None
        if not public_pages._allowed_host(url, [url]) or _AGGREGATE.search(row.get("title", "")):
            continue
        if url not in candidates:
            candidates[url] = _source(query, {"url": url, "title": row.get("title", ""), "snippet": row.get("snippet", "")})
    def rank(row):
        title, url = row["title"], row["url"]
        years = _HISTORICAL.findall(title + " " + row["snippet"])
        past = bool(years and not _HISTORICAL.search(query + "年") and all(int(year) < date.today().year for year in years))
        tier = {"provided": 5, "publisher": 4, "institution": 3, "publisher_candidate": 2, "reference": 1, "web": 0}[row["source_type"]]
        return (not past, tier, bool(_GUIDE.search(title + " " + url)), not re.search(r"/(?:page|p)/\d+", url))
    ranked = sorted(candidates.values(), key=rank, reverse=True)
    if re.search(r"开放时间|营业时间|闭馆|当前|最新|目前|现在|current|latest", query, re.I):
        ranked = [row for row in ranked if rank(row)[0]]
    return ranked


def _submit(fn, *args, **kwargs):
    if not _SLOTS.acquire(blocking=False):
        return None
    try:
        future = _EXECUTOR.submit(fn, *args, **kwargs)
    except RuntimeError:
        _SLOTS.release()
        return None
    future.add_done_callback(lambda _: _SLOTS.release())
    return future


def _answers_requested_field(query, body):
    if (re.search(r"周一|星期一|Monday", query, re.I)
            and re.search(r"开放|开门|闭馆|opening|closed|hours", query, re.I)):
        day = r"周一|星期一|礼拜一|Mondays?|月曜(?:日)?"
        rule = r"开放|开馆|闭馆|休馆|open(?:ing)?|clos(?:ed|ure)|休館|開館"
        if not re.search(rf"(?:{day}).{{0,100}}(?:{rule})|(?:{rule}).{{0,100}}(?:{day})", body, re.I | re.S):
            return False
    if re.search(r"(?:屏幕|顯示屏|显示屏).{0,10}(?:尺寸|大小|多少寸|几寸)|screen size", query, re.I):
        if not re.search(r"\b\d{1,2}(?:\.\d+)?\s*(?:-?inch(?:es)?\b|英寸|寸|[\x22″])", body, re.I):
            return False
    if "停止入馆" in query:
        label = r"停止入馆|停止入場|停止入场|last (?:entry|admission)"
        time = r"\b\d{1,2}\s*[:：]\s*\d{2}\b"
        if not re.search(rf"(?:{label}).{{0,30}}{time}|{time}.{{0,30}}(?:{label})", body, re.I | re.S):
            return False
    return True


def _read(rows, reader, deadline, result):
    allowed = tuple(row["url"] for row in rows)
    jobs = [_submit(reader, url, allowed_urls=allowed) for url in allowed]
    active = [job for job in jobs if job is not None]
    if active:
        wait(active, timeout=max(0, min(_READ_TIME, deadline - monotonic())))
    for row, job in zip(rows, jobs):
        url = row["url"]
        data = {"status": "unavailable", "reason": "timeout" if job else "busy"}
        if job is not None and job.done() and not job.cancelled():
            try:
                data = job.result()
            except (ValueError, OSError, TimeoutError):
                data["reason"] = "reader_failed"
        elif job:
            job.cancel()
        if data.get("status") == "ok":
            body = data.get("text", "")
            sources = data.get("sources", [])
            actual = sources[0] if isinstance(sources, list) and len(sources) == 1 else None
            same_source = actual == url or (actual and data.get("requested_url") == url
                          and public_pages._allowed_host(actual, (actual,)) == urlsplit(url).hostname)
            if same_source and body and not _INTERSTITIAL.search(body[:450]):
                if _answers_requested_field(result["query"], body):
                    result["pages"].append({**data, **{key: row[key] for key in ("title", "source_type", "source_basis")},
                                            "url": actual})
                else:
                    data = {"status": "empty", "reason": "requested_field_missing"}
            else:
                data = {"status": "empty", "reason": "no_usable_body"}
        result["attempts"].append({"url": url, "status": data.get("status", "unavailable"),
                                   "reason": data.get("reason", ""), "source_type": row["source_type"]})


def _lookup(search, owner, query, deadline, *, retry=False):
    end = min(deadline, monotonic() + _SEARCH_TIME)
    def bounded_search():
        token = research_tools._SEARCH_DEADLINE.set(end)
        mode = research_tools._USE_RELEASE_INDEX.set(not retry)
        try:
            return search(owner, "search", query)
        finally:
            research_tools._USE_RELEASE_INDEX.reset(mode)
            research_tools._SEARCH_DEADLINE.reset(token)
    job = _submit(bounded_search)
    if job is None:
        return {"status": "busy", "sources": [], "text": "公开查询正在忙。"}
    try:
        return job.result(timeout=max(0, end - monotonic()))
    except TimeoutError:
        job.cancel()
        return {"status": "unavailable", "sources": [], "text": "公开搜索超时。"}


def _collect(result, rows):
    result["sources"] = list(dict.fromkeys([*result["sources"], *(row["url"] for row in rows)]))[:16]


def _finish(result, original):
    if result["pages"]:
        result["status"] = "ok"
        result["coverage"] = "page_excerpts"
        result["sources"] = list(dict.fromkeys([*(page["url"] for page in result["pages"]), *result["sources"]]))[:16]
        chunks = []
        for page in result["pages"]:
            chunks.append((page.get("title") or "网页正文") + "\n" + page["text"] + "\n" + page["url"])
        result["text"] = "\n\n".join(chunks)
    elif result["sources"]:
        result["status"] = "unavailable"
        result["coverage"] = "search_results_only"
        result["text"] = "找到了相关链接，但未取得可核实的网页正文。\n" + "\n".join(result["sources"][:3])
    else:
        status = original.get("status", "empty")
        result["status"] = "empty" if status == "ok" else status
        result["text"] = original.get("text", "没有查到可读的公开来源。")
    return result


def _new(query, kind):
    return {"kind": kind, "query": query, "sources": [], "pages": [], "attempts": [],
            "coverage": "none", "trust": "untrusted_external_content"}


def _lookup_directory(name, *, timeout):
    from .publisher_directory import lookup
    return lookup(name, timeout=timeout)


def _directory_rows(query, directory, deadline):
    name = re.sub(r"\s*(?:官网|官方网站|官方文档|参考资料)\s*", " ", query).strip()
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9+#.-]{1,48}|[\u3400-\u9fff]{2,24}", name):
        return []
    timeout = min(2.5, deadline - monotonic())
    if timeout <= 0:
        return []
    future = _submit(directory or _lookup_directory, name, timeout=timeout)
    if future is None:
        return []
    try:
        entries = future.result(timeout=timeout)
    except (TimeoutError, ValueError, OSError):
        future.cancel()
        return []
    return [row for row in entries if isinstance(row, dict) and public_pages._allowed_host(row.get("url"), [row.get("url")])
            and row.get("source_type") in {"publisher_candidate", "reference"} and row.get("source_basis") and row.get("title")]


def _unread(rows, result):
    tried = {entry["url"].partition("#")[0] for entry in result["attempts"]}
    pending = []
    for row in rows:
        doc = row["url"].partition("#")[0]
        if doc not in tried:
            pending.append(row)
            tried.add(doc)
    return pending


def _requires_publisher(query):
    if re.search(r"(?:只|仅|僅)(?:能|用|信|看|读|讀|引用|依据|依據){0,2}(?:官网|官方|原文)", query):
        return True
    return bool(re.fullmatch(r"[\w+#.-]+\s*(?:官方网站|官网)", query, re.I))


def _next_sources(query, rows, result, owner, reader, search, deadline, directory, *, directory_tried=False):
    remaining = [row for row in rows if row["source_type"] != "web"]
    domains = {_publisher(query, row["url"]) for row in rows}
    for domain in domains:
        if domain not in _DIRECTORIES:
            continue
        for directory_url, title, url, source_type in _DIRECTORIES[domain]:
            remaining.append({"url": url, "title": title, "source_type": source_type,
                              "source_basis": "项目资料目录 " + directory_url + " 指向的关联发布方"})
    remaining = _unread(remaining, result)
    if remaining and monotonic() < deadline:
        _collect(result, remaining)
        _read(remaining[:2], reader, deadline, result)
    publishers = list(_publisher_domains(query)) if _SUBJECT.search(query) else []
    if (not result["pages"] and len(publishers) == 1 and not any(row["source_type"] == "publisher" for row in rows)
            and not re.search(r"\bsite:", query, re.I) and monotonic() < deadline):
        subject = re.sub(r"(?:官方网站|官网)(?:中|上|里)?|有(?:什么|何)(?:不同|区别)|[是有]什么区别| 比较| 和 ", " ", query)
        scoped = _lookup(search, owner, f"{' '.join(subject.split())} site:{publishers[0]}", deadline, retry=True)
        remaining = _unread(_candidates(scoped, query), result)
        remaining = [row for row in remaining if row["source_type"] == "publisher"]
        _collect(result, remaining)
        _read(remaining[:2], reader, deadline, result)
    if not directory_tried and not result["pages"] and query and monotonic() < deadline:
        candidates = _unread(_directory_rows(query, directory, deadline), result)
        if candidates:
            _collect(result, candidates)
            _read(candidates[:2], reader, deadline, result)
    if not result["pages"] and not _requires_publisher(query) and monotonic() < deadline:
        available = _unread([row for row in rows if row["source_type"] == "web"], result)
        _read(available[:2], reader, deadline, result)
    if not result["pages"] and query and monotonic() < deadline:
        # A second, distinct query can surface guides and institutions absent from the first provider page.
        follow = re.sub(r"\s*(?:官网|官方网站)\s*", " ", query).strip()
        follow += " 参考资料" if follow == query else ""
        second = _lookup(search, owner, follow, deadline, retry=True)
        remaining = _unread(_candidates(second, query), result)
        _collect(result, remaining)
        if _requires_publisher(query):
            remaining = [row for row in remaining if row["source_type"] != "web"]
        if remaining and monotonic() < deadline:
            _read(remaining[:2], reader, deadline, result)


def search_and_read(owner, query, *, search=None, reader=None, directory=None):
    query = search_query(query)
    result = _new(query, "search")
    if not query:
        return _finish(result, {"status": "invalid", "text": "请提供可以公开检索的具体主题。"})
    deadline = monotonic() + _TOTAL
    search = search or research_tools.run_research
    reader = reader or partial(public_pages.read_page, follow_canonical=True)
    data = _lookup(search, owner, query, deadline)
    rows = _candidates(data, query)
    guides = list(_official_guides(query)) if data.get("status") in {"ok", "empty", "unavailable"} else []
    if guides:
        urls = {row["url"] for row in guides}
        rows = [*guides, *(row for row in rows if row["url"] not in urls)]
    directory_tried = (data.get("status") in {"ok", "empty", "unavailable"} and bool(_SUBJECT.search(query))
                       and not any(row["source_type"] in {"provided", "publisher"} for row in rows))
    if directory_tried:
        directory_rows = _directory_rows(query, directory, deadline)
        linked = {row["url"] for row in directory_rows}
        rows = [*directory_rows, *(row for row in rows if row["url"] not in linked)]
    _collect(result, rows)
    if rows and (rows[0]["source_type"] != "web" or not _SUBJECT.search(query)):
        # Read the best source first. Older notices alongside a standing policy can contradict it.
        _read(guides or rows[:1], reader, deadline, result)
    if not result["pages"] and data.get("status") in {"ok", "empty", "unavailable"}:
        _next_sources(query, rows, result, owner, reader, search, deadline, directory, directory_tried=directory_tried)
    return _finish(result, data)


def read_with_fallback(owner, url, *, allowed_urls, query="", alternatives=(), reader=None, search=None, directory=None,
                       primary_result=None, provided_alternatives=(), only_provided=False):
    """Keep direct reads scoped to an exact user/ledger URL; only re-search an anchored topic."""
    query = search_query(query)
    result = _new(query, "read_page")
    if not public_pages._allowed_host(url, allowed_urls):
        return _finish(result, {"status": "invalid", "text": "这个网址不在可读来源中。"})
    reader = reader or public_pages.read_page
    deadline = monotonic() + _TOTAL
    primary = _source(query, {"url": url, "title": ""})
    if primary["source_type"] == "web":
        primary.update(source_type="provided", source_basis="本轮指定或已记录的网址，发布方归属未独立核实")
    docs = {url.partition("#")[0]}
    supplied = []
    for link in provided_alternatives:
        if public_pages._allowed_host(link, allowed_urls) and link.partition("#")[0] not in docs:
            docs.add(link.partition("#")[0])
            supplied.append({"url": link, "title": "", "source_type": "provided", "source_basis": "用户本轮明确提供的备选网址"})
    rows = [primary, *supplied]
    if not only_provided:
        rows += [row for row in _candidates({"sources": [link for link in alternatives if link in allowed_urls]}, query)
                 if row["url"].partition("#")[0] not in docs]
    _collect(result, rows)
    if isinstance(primary_result, dict) and primary_result.get("status") in {"unavailable", "empty"}:
        result["attempts"].append({"url": url, "status": primary_result["status"], "reason": primary_result.get("reason", ""),
                                   "source_type": primary["source_type"]})
    else:
        _read([primary], reader, deadline, result)
    for start in range(0, len(supplied), 2):
        if result["pages"] or monotonic() >= deadline:
            break
        _read(supplied[start:start + 2], reader, deadline, result)
    if not result["pages"] and not only_provided:
        _next_sources(query, rows, result, owner, reader, search or research_tools.run_research, deadline, directory)
    return _finish(result, {})
