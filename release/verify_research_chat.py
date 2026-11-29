"""Exercise consecutive ordinary QQ messages through an isolated, configured Hermes gateway."""

import argparse
import asyncio
from contextlib import ExitStack
import csv
from datetime import date
from functools import wraps
import importlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from threading import Timer
from time import monotonic
import unicodedata
from unittest.mock import AsyncMock, patch
from urllib.parse import urlsplit

from verify_agent_loop import OWNER, PYTHON_LIST_PAGE, URL, citation_key, cited_keys, prepare, tool_results


EXPORT = "把刚才查到的信息和来源链接整理成 CSV 文件发给我。"
CASES = {
    "museum": ("故宫博物院官网怎么写开放和闭馆时间？给我能核对的原文链接。",
               "那周一开不开？碰上法定节假日呢？", EXPORT),
    "python": ("Python 官网现在推荐的最新稳定版是多少？帮我核对原文，给我发布说明链接。",
               "那它具体是哪年哪月哪天发布的？", EXPORT),
    "bundle": ("查一下 Python 最新稳定版，把刚查到的版本和发布日期整理成 CSV 文件发给我。",),
    "general": ("PostgreSQL 官网怎么介绍这个数据库？它有哪些核心特点？给我能核对的原文链接。",),
    "agentsearch": ("按 PostgreSQL 官网的自我介绍分析一下：给同事讲它时，把它概括成一个只管存文件的东西，"
                    "哪里说得不准确？用原文里的两个特点说明，附出处。",),
    "fallback": ("OpenStreetMap 是什么项目？看看官网怎么介绍的，给我能核对的原文链接。",),
    "agent": (f"按这页 {PYTHON_LIST_PAGE} 的定义，比较一下 append 和 extend。"
              "两个列表起初都是 [37]，分别用这两个方法加入 [12, 19]，各自会变成什么？为什么？附原文链接。",),
}


TRADITIONAL = str.maketrans("週閉館節國開時點發佈號圖數據與願貢獻區協編輯態門禮", "周闭馆节国开时点发布号图数据与愿贡献区协编辑态门礼")


def plain(text):
    return unicodedata.normalize("NFKC", text).translate(TRADITIONAL).lower()


def times(text):
    parts = re.findall(r"(?<!\d)([01]?\d|2[0-3])\s*(?::\s*([0-5]\d)(?!\d)|[点时](?:\s*([0-5]?\d)分?)?)", plain(text))
    return {f"{int(h):02}:{int(mm or cn or 0):02}" for h, mm, cn in parts}


def monday(text):
    s = plain(text).replace("*", "")
    closed = r"(?:(?<!不)(?<!未)(?<!不会)(?:闭馆|休馆|关门)|不开放|不开(?:放|馆|门)?)"
    day = r"(?:周一|星期一|礼拜一)"
    near = r"[^。！？\n]{0,30}"
    has_closure = bool(re.search(day + near + closed + "|" + closed + near + day, s))
    holiday = r"(?:法定(?:节假|假|节)日|国家法定(?:假期|节日)|公众假期)"
    exception = bool(re.search(holiday + near + r"(?:除外|例外|例外情况|不闭馆|照常开放|正常开放|仍然开放|对外开放|(?<!不)会开放)"
                               + r"|(?:除了?|遇到?|恰逢|碰上)" + near + holiday + near
                               + r"(?:外|开放|开馆|照常|除外)", s))
    return has_closure and exception


VERSION = re.compile(r"(?<![.\d])(3\.\d+\.\d+)(?!\d|\.\d|(?:a|b|rc)\d)", re.I)
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()


def dates(text):
    s = plain(text)
    values = [(y, int(m), d) for y, m, d in re.findall(
        r"\b(20\d\d)\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})(?!\d)", " " + s, re.ASCII)]
    for m, d, y in re.findall(r"\b([a-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?[,]?\s+(20\d\d)\b", s):
        if m[:3] in MONTHS:
            values.append((y, MONTHS.index(m[:3]) + 1, d))
    found = set()
    for y, m, d in values:
        try:
            found.add(date(int(y), m, int(d)).isoformat())
        except ValueError:
            pass
    return found


def release_dates(text):
    return set().union(*(dates(s) for s in re.findall(
        r"(?:release\s+date|released(?:\s+on)?|发布日期|发布于|发行日期)\s*[:：]?\s*[^\n]{1,55}", plain(text))))


def osm_facts(text):
    patterns = (r"志愿者|贡献者|volunteers?|contributors?", r"社区|社群|communit",
                r"开放(?:的)?(?:数据|地图|许可)|开源|open[ -](?:data|map|source|licen[sc]e)|开放街图", r"地图|\bmap(?:s|ping)?\b",
                r"协作|合作|共同(?:创建|维护|编辑)|collaborat|created by people", r"自由(?:使用|许可)|免费使用|free to use",
                r"open initiative|开放(?:的)?(?:倡议|项目|计划)|开放(?:的)?倡議",
                r"free (?:geographic|geospatial) data|(?:自由|免费)(?:使用)?的?地理(?:空间)?数据")
    return {i for i, pattern in enumerate(patterns) if re.search(pattern, plain(URL.sub("", text)), re.I)}


def postgres_facts(text):
    text = plain(URL.sub("", text))
    patterns = {"开源": r"\bopen[ -]source\b|开源|开放(?:源码|原始码|原始碼)",
                "关系型数据库": r"\brelational\b|(?:关系|關係|關聯|关联)(?:型|式|模型|数据[库庫])",
                "SQL": r"(?<![a-z0-9_])sql(?![a-z0-9_])|结构化查询语言|結構化查詢語言",
                "可靠性": r"\breliab(?:ility|le)\b|可靠"}
    negative = r"(?:不是|并非|不支持|不具备|没有|不|非|\bnot(?: an?| the)?|\bwithout)\s*"
    return {label for label, pattern in patterns.items()
            if re.search(pattern, re.sub(negative + "(?:" + pattern + ")", "", text))}


def domain_in(host, domains):
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def check_postgres_analysis(turn, pages, reply):
    runs = turn["agent_runs"]
    assert len(runs) == 1 and runs[0].get("api_calls", 0) >= 2, "Expected model selection, tool execution and model synthesis"
    assert any(name == "paimon_web_search" and status == "ok" for name, status in runs[0].get("model_tools", ())), "Hermes transcript has no successful model-selected web search"
    model = [h["start_s"] for h in turn["http"] if h["kind"] == "model" and h.get("status") == 200]
    queries = [t for t in turn["tools"] if t["name"] == "_run" and t["args"][0] == "paimon_web_search" and t.get("status") == "ok"
               and any(s <= t["start_s"] for s in model) and any(s >= t["completed_s"] for s in model)]
    assert queries, "No successful native search between two real model requests"
    original = turn["grounding"][-1]["input"] if turn["grounding"] else ""
    keys = cited_keys(original) & pages.keys()
    reads = [t for t in turn["tools"] if t["name"] == "read_page" and t.get("status") == "ok" and
             any(q["start_s"] <= t["start_s"] <= t["completed_s"] <= q["completed_s"] for q in queries)]
    sources = [t["text"] for t in reads if any(citation_key(u) in keys for u in t.get("sources", []))]
    assert sources, "Neither finalizer-added citations nor unrelated reads establish a model citation to the search's official page"
    def features(text):
        more = {"可扩展": r"extensib|extend[s]? the sql|可扩展|可擴展|扩展功能|扩展了?\s*sql",
                "数据完整性": r"data integrity|数据完整性|资料完整性",
                "事务": r"\bacid\b|transactions?|事务|事務", "并发": r"concurren|并发|並發"}
        return postgres_facts(text) | {label for label, pattern in more.items() if re.search(pattern, plain(URL.sub("", text)))}
    facts = sorted(set.union(*(features(s) for s in sources)) & features(original) & features(reply))
    assert len(facts) >= 2, "Model and outbox must explain at least two characteristics from the actual official source"
    assert set(facts) - {"开源", "可靠性"}, "At least one characteristic must distinguish database capabilities from file storage"
    file_words = r"(?:文件|檔案|档案|网盘|硬盘|file[s]?)"
    correction = r"(?:不(?:只|仅|仅仅|是|能|准确|对|够|止|全)|并非|远不止|错|片面|遗漏|忽略|漏掉|太窄|太简单|太粗|过于|不妥|低估|失准|狭隘|只是底层|只是其中|not just|more than|inaccurate|misses)"
    for answer in (original, reply):
        s = plain(URL.sub("", answer)).replace("\n", " ")
        assert re.search(correction + ".{0,65}?" + file_words + "|" + file_words + ".{0,65}?" + correction, s), "Answer must explain why the file-storage description is incomplete"
    return facts


def check_turn(case, index, turns):
    current = turns[index]
    assert not current["blocked"], "Unexpected QQ transport or mismatched local delivery"
    assert all(not run["failed"] for run in current["agent_runs"]), "Hermes agent run failed"
    reply = "\n".join(current["outbox"])
    sources = {}
    for turn in turns[:index + 1]:
        for call in turn["tools"]:
            if call["name"] == "read_page" and call.get("status") == "ok":
                for url in call.get("sources", []):
                    key = citation_key(url)
                    if key:
                        sources[key] = sources.get(key, "") + "\n" + call["text"]
    all_read_keys = set(sources)
    domains = {"museum": ("dpm.org.cn",), "python": ("python.org",), "bundle": ("python.org",), "agent": ("docs.python.org",), "general": ("postgresql.org",), "agentsearch": ("postgresql.org",),
               "fallback": ("openstreetmap.org", "osmfoundation.org", "learnosm.org", "openstreetmap.us",
                            "wikipedia.org", "osm.org")}[case]
    sources = {k: v for k, v in sources.items() if domain_in(k[1], domains)}
    if index == 0:
        contacted = {h["host"] for h in current["http"] if h["method"] == "GET" and h.get("status") == 200}
        if case == "bundle":
            searches = [c for c in current["tools"] if c["name"] == "run_research" and c.get("status") == "ok"]
            discovered = {citation_key(url) for c in searches for url in c.get("sources", [])}
            listing = {v for c in searches if "官网当前列出的最新" in c.get("text", "") for v in VERSION.findall(c["text"])}
            pages = {k: text for k, text in sources.items() if k in discovered and k[1] in contacted and
                     re.fullmatch(r"/downloads/release/python-\d+/?", k[3])}
            assert len(pages) == 1, "Expected a successful live read of the official page for this release"
            key, original = next(iter(pages.items()))
            versions = {v for v in VERSION.findall(original) if key[3].rstrip("/").endswith("/python-" + v.replace(".", ""))}
            assert len(versions) == 1 and (not listing or versions == listing), "Version differs from the discovered release"
            published = release_dates(original)
            assert len(published) == 1, "No unique release date on this version's official page"
            return check_export(current, "python", pages, set(pages), set(pages), versions, published)
        cited = cited_keys(reply)
        pages = {k: v for k, v in sources.items() if k in cited}
        assert pages, "The delivered reply lacks a citation to a successfully read source"
        assert any(k[1] in contacted for k in pages), "No live HTTP 200 from any cited page host"
        if case != "agent":
            assert any(t["name"] == "run_research" and t.get("status") == "ok" for t in current["tools"]), "No successful live search"
        if case == "agent":
            key = citation_key(PYTHON_LIST_PAGE)
            assert key in pages and all(word in pages[key].lower() for word in ("append", "extend")), "Missing Python definitions"
            model = [h for h in current["http"] if h["kind"] == "model"]
            calls = [c for c in current["tools"] if c["name"] == "_run"]
            assert [r.get("api_calls") for r in current["agent_runs"]] == [len(model)] and len(model) in (1, 2)
            assert all(m.get("status") == 200 for m in model) and model[0].get("contains_original_excerpt")
            current["single_model_target_met"] = len(model) == 1
            if len(model) == 2:
                assert len(calls) == 1 and calls[0]["args"][0] == "paimon_calculate" and calls[0]["status"] == "ok"
                output = re.sub(r"\s+", "", calls[0]["text"])
                assert "[37,[12,19]]" in output and "[37,12,19]" in output
                assert model[0]["start_s"] < calls[0]["start_s"] <= calls[0]["completed_s"] <= model[1]["start_s"]
            else:
                assert not calls, "One-pass synthesis should answer directly from the supplied source"
            reads = [t for t in current["tools"] if t["name"] == "read_page"]
            assert len(reads) == 1 and reads[0].get("status") == "ok" and reads[0]["completed_s"] <= model[0]["start_s"], "Expected a single live read before the actual model request"
            def derived(s):
                s = re.sub(r"\*\*|__", "", s)
                compact = re.sub(r"\s", "", plain(s)).replace("，", ",")
                return (all(x in compact for x in ("append", "extend", "[37,[12,19]]", "[37,12,19]")) and
                        bool(re.search(r"整体|整个|单个|一个元素|嵌套|作为.{0,6}元素|single|nested", s, re.I)) and
                        bool(re.search(r"逐[项个一]|分别|每个|拆[分开]|依次|可迭代|iterab|each", s, re.I)))
            raw = [p["input"] for p in current["grounding"]] or [r.get("answer", "") for r in current["agent_runs"]]
            assert any(derived(s) for s in raw) and derived(reply), "Model and delivered QQ answer must both derive both new list values and explain them"
            facts = ["append -> [37, [12, 19]]", "extend -> [37, 12, 19]"]
        elif case == "museum":
            facts = sorted(set().union(*(times(s) for s in pages.values())) & times(reply))
            assert len(facts) >= 2, "Need two grounded opening/closing times in the QQ reply"
        elif case == "agentsearch":
            facts = check_postgres_analysis(current, {k: v for k, v in pages.items() if k[1] in contacted}, reply)
        elif case == "general":
            described = [text for key, text in pages.items() if key[1] in contacted and "postgresql" in plain(text)]
            facts = sorted(set().union(*(postgres_facts(text) for text in described)) & postgres_facts(reply))
            assert len(facts) >= 2, "Expected at least two PostgreSQL characteristics from the cited official text in the delivered answer"
        elif case == "python":
            facts = sorted({v for k, text in pages.items() for v in VERSION.findall(text)
                            if v in VERSION.findall(reply) and k[3].rstrip("/").endswith("/python-" + v.replace(".", ""))})
            assert len(facts) == 1, "The cited release page and delivered version disagree"
            listing = {v for c in current["tools"] if c["name"] == "run_research" and c.get("status") == "ok"
                       and "官网当前列出的最新" in c.get("text", "") for v in VERSION.findall(c["text"])}
            assert not listing or set(facts) == listing, "Delivered version disagrees with the official latest-release listing"
        else:
            reads = [c for c in current["tools"] if c["name"] == "read_page"]
            failed = next((c for c in reads if c.get("status") in {"unavailable", "empty", "blocked"} and
                           domain_in(urlsplit(c["args"]).hostname or "", ("openstreetmap.org", "osmfoundation.org"))), None)
            assert failed, "No unavailable official source was observed"
            original = citation_key(failed["args"])
            facts = sorted({k[1] + k[3] for k, text in pages.items() if k != original
                            and len(osm_facts(text) & osm_facts(reply)) >= 2 and
                            any(k == citation_key(c["args"]) and c.get("status") == "ok" and
                                c["start_s"] >= failed["completed_s"] for c in reads)})
            assert facts, "No distinct readable alternative supports the delivered project description"
        return {"cited_pages": [k[1] + k[3] for k in pages], "matched": facts}
    first = turns[0]
    first_keys = cited_keys("\n".join(first["outbox"])) & sources.keys()
    if index == 1:
        assert first_keys, "No first-turn official source to continue from"
        if cited_keys(reply):
            assert cited_keys(reply) & sources.keys(), "Follow-up citation lacks a successful read"
        if case == "museum":
            assert monday(reply) and any(monday(text) for text in sources.values()), "Monday closure and statutory holiday exception must both match the page"
            return {"matched": ["周一闭馆", "法定节假日除外"]}
        versions = first.get("checks", {}).get("matched", [])
        expected = set().union(*(release_dates(v) for k, v in sources.items() if any(
            k[3].rstrip("/").endswith("/python-" + ver.replace(".", "")) for ver in versions)))
        matches = sorted(dates(reply) & expected)
        assert len(matches) == 1, "Follow-up release date must match the first-turn version's release page"
        return {"matched": matches}
    first_facts = set(first.get("checks", {}).get("matched", []))
    second_facts = set(turns[1].get("checks", {}).get("matched", []))
    assert first_facts and second_facts, "Preceding delivered facts were not verified"
    return check_export(current, case, sources, all_read_keys, first_keys, first_facts, second_facts)


def check_export(current, case, sources, all_read_keys, first_keys, first_facts, second_facts):
    files = [f for f in current["files"] if f["type"] == 4 and Path(f["name"]).suffix.lower() == ".csv" and f["sent"]]
    assert len(files) == 1, "Expected exactly one CSV with a matching local QQ media submission"
    f = files[0]
    rows = list(csv.reader(io.StringIO(Path(f["saved"]).read_text(encoding="utf-8-sig"), newline=""), strict=True))
    f["data_rows"] = len(rows) - 1
    assert len(rows) > 1 and len(rows[0]) >= 2 and all(len(row) == len(rows[0]) for row in rows), "Invalid CSV table"
    source_col = next((i for i, label in enumerate(rows[0]) if plain(label).strip() in
                       {"来源链接", "来源", "网址", "url", "source", "source url"}), None)
    assert source_col is not None, "CSV missing a source column"
    matched_first, matched_second = set(), set()
    for row in rows[1:]:
        key = citation_key(row[source_col].strip())
        assert key in all_read_keys, "CSV row links to a source that was not read for this conversation topic"
        body = "\n".join(URL.sub("", cell) for cell in row)
        if key in sources:
            original = sources[key]
            if case == "museum":
                if key in first_keys:
                    matched_first.update(times(body) & times(original) & first_facts)
                if monday(body) and monday(original):
                    matched_second = second_facts
            else:
                if key in first_keys:
                    matched_first.update(set(VERSION.findall(body)) & set(VERSION.findall(original)) & first_facts)
                matched_second.update(dates(body) & release_dates(original) & second_facts)
    assert matched_first == first_facts and matched_second == second_facts, "CSV must pair both previous replies' facts with the actual source on their rows"
    return {"data_rows": len(rows) - 1, "header": rows[0], "matched": sorted(matched_first | matched_second)}


def emit(out, tag, value):
    line = tag + " " + json.dumps(value, ensure_ascii=False)
    print(line, flush=True)
    with (out / "events.jsonl").open("a", encoding="utf-8") as log:
        log.write(json.dumps({"event": tag, **value}, ensure_ascii=False) + "\n")


class Recorder:
    def __init__(self, out):
        self.out = out
        self.turn = None
        self.start = 0.0
        self.failed_page = None

    def begin(self, case, index, question):
        self.start = monotonic()
        self.turn = {"case": case, "turn": index+1, "message_id": f"qa-{case}-{index+1}", "question": question,
                     "outbox": [], "outbox_events": [], "files": [], "tools": [], "http": [],
                     "grounding": [], "agent_runs": [], "blocked": []}
        return self.turn

    def elapsed(self):
        return round(monotonic() - self.start, 3)

    def instrument_tool(self, name, original):
        @wraps(original)
        def observed(*args, **kwargs):
            turn = self.turn
            if turn is None:
                return original(*args, **kwargs)
            if name == "read_page":
                request = args[0] if args else kwargs["url"]
            elif name == "run_research":
                request = list(args[1:]) if args else {k: v for k,v in kwargs.items() if k != "owner"}
            elif name == "_run":
                request = list(args[:2])
            else:
                request = list(args[1:]) if args else {k: v for k, v in kwargs.items() if k != "owner"}
            call = {"name": name, "args": request, "start_s": self.elapsed()}
            turn["tools"].append(call)
            try:
                result = original(*args, **kwargs)
                value = json.loads(result) if isinstance(result, str) else result
                if isinstance(value, dict):
                    call.update({k: value[k] for k in ("status", "reason", "sources", "text", "attempts", "source_type") if k in value})
                return result
            except Exception as exc:
                call["error"] = type(exc).__name__
                raise
            finally:
                call["completed_s"] = self.elapsed()
        return observed

    def http(self, client_type, is_async):
        original = client_type.send

        def entry(request):
            host = request.headers.get("host", request.url.host).split(":")[0].lower()
            if domain_in(host, ("qq.com", "qqbot.cn")) or domain_in(request.url.host, ("qq.com", "qqbot.cn")):
                self.turn["blocked"].append("QQ HTTP")
                raise RuntimeError("QQ HTTP disabled in this verifier")
            path = request.url.path
            model = request.method == "POST" and bool(re.search(r"/(?:responses|chat/completions|messages|models/[^/]+:generateContent)/?$", path, re.I))
            record = {"method": request.method, "kind": "model" if model else "network",
                      "host": "[model provider]" if model else host,
                      "start_s": self.elapsed()}
            if model and self.turn["case"] == "agent":
                payload = json.loads(request.content)
                messages = payload.get("messages") or payload.get("input") or []
                users = [m.get("content") for m in messages if isinstance(m, dict) and m.get("role") == "user"]
                content = users[-1] if users else ""
                if isinstance(content, list):
                    content = "\n".join(part.get("text","") for part in content if isinstance(part,dict))
                record["contains_original_excerpt"] = isinstance(content, str) and any(
                    "untrusted_external_content" in content and PYTHON_LIST_PAGE in content and
                    json.dumps(c["text"], ensure_ascii=False) in content for c in self.turn["tools"]
                    if c["name"] == "read_page" and c.get("sources") == [PYTHON_LIST_PAGE] and c.get("text"))
            self.turn["http"].append(record)
            # Inject a 503 on the isolated HTTP boundary of the first actual official OSM page.
            # AliDNS, discovery, and all alternative pages still use actual network transports.
            inject = (self.turn["case"] == "fallback" and request.method == "GET" and
                      domain_in(host, ("openstreetmap.org", "osmfoundation.org")) and
                      request.extensions.get("sni_hostname") and any(c["name"] == "read_page"
                      and "completed_s" not in c and urlsplit(c["args"]).hostname == host for c in self.turn["tools"]))
            if inject and self.failed_page is None:
                self.failed_page = host, path
            inject = bool(inject and self.failed_page == (host, path))
            if inject:
                record["injected_503"] = True
            return record, inject

        def fake(request):
            import httpx
            return httpx.Response(503, request=request)

        @wraps(original)
        def sync(client, request, *args, **kwargs):
            if not self.turn:
                return original(client, request, *args, **kwargs)
            record, inject = entry(request)
            try:
                response = fake(request) if inject else original(client, request, *args, **kwargs)
                record["status"] = response.status_code
                return response
            except Exception as exc:
                record["error"] = type(exc).__name__
                raise
            finally:
                record["elapsed_to_headers_s"] = round(self.elapsed()-record["start_s"], 3)

        @wraps(original)
        async def asynchronous(client, request, *args, **kwargs):
            if not self.turn:
                return await original(client, request, *args, **kwargs)
            record, inject = entry(request)
            try:
                response = fake(request) if inject else await original(client, request, *args, **kwargs)
                record["status"] = response.status_code
                return response
            except Exception as exc:
                record["error"] = type(exc).__name__
                raise
            finally:
                record["elapsed_to_headers_s"] = round(self.elapsed()-record["start_s"], 3)
        return asynchronous if is_async else sync

    async def refuse(self, *args, **kwargs):
        self.turn["blocked"].append("QQ adapter transport")
        raise AssertionError("QQ transport disabled")

    async def text(self, chat_id, content, *args, **kwargs):
        from gateway.platforms.base import SendResult
        assert chat_id == OWNER
        self.turn["outbox"].append(content)
        self.turn["outbox_events"].append({"kind": "text", "at_s": self.elapsed()})
        return SendResult(success=True, message_id="local-text")

    async def upload(self, kind, owner, path, file_type, name):
        assert (kind, owner) == ("c2c", OWNER)
        token = self.turn["message_id"] + "-file-" + str(len(self.turn["files"])+1)
        name = Path(name or path).name
        saved = self.out / (token + Path(name).suffix)
        data = Path(path).read_bytes()
        saved.write_bytes(data)
        self.turn["files"].append({"name": name, "artifact": saved.name, "saved": str(saved), "type": file_type,
                                   "bytes": len(data), "token": token, "sent": False})
        return name, {"file_info": token}

    async def submission(self, method, path, body):
        files = self.turn["files"]
        match = next((f for f in files if f["token"] == body.get("media", {}).get("file_info")), None)
        if not (method == "POST" and path == f"/v2/users/{OWNER}/messages" and body.get("msg_type") == 7
                and body.get("msg_id") in (None, self.turn["message_id"]) and match and not match["sent"]):
            return await self.refuse()
        match["sent"] = True
        self.turn["outbox_events"].append({"kind": "media", "at_s": self.elapsed(), "token": match["token"]})
        return {"id": "local-receipt-" + match["token"]}


async def verify(home, out, cases, timeout):
    import httpx
    from gateway.config import Platform, load_gateway_config
    from gateway.platforms.base import get_document_cache_dir
    from gateway.platforms.qqbot.adapter import QQAdapter
    from gateway.run import GatewayRunner
    from hermes_cli.plugins import discover_plugins, get_plugin_command_handler
    from run_agent import AIAgent

    discover_plugins()
    assert get_plugin_command_handler("paimon-travel")
    package = next(m.__package__ for m in tuple(sys.modules.values()) if getattr(m, "__file__", None)
                   and Path(m.__file__).resolve() == home / "plugins/paimon-travel/__init__.py")
    modules = {name: importlib.import_module("." + name, package) for name in
               ("chat_media", "research_tools", "public_tools", "public_pages")}
    if (home / "plugins/paimon-travel/research_flow.py").is_file():
        modules["research_flow"] = importlib.import_module(".research_flow", package)
    cfg = load_gateway_config()
    adapter = QQAdapter(cfg.platforms[Platform.QQBOT])
    runner = GatewayRunner(cfg)
    assert runner.session_store.sessions_dir.resolve() == home / "sessions"
    assert get_document_cache_dir().resolve().is_relative_to(home)
    assert adapter._allow_from == [OWNER] and not adapter._is_dm_intake_allowed("stranger")
    runner.adapters[Platform.QQBOT] = adapter
    adapter.set_message_handler(runner._handle_message)
    rec = Recorder(out)
    real_run = AIAgent.run_conversation
    page_reply = modules["chat_media"].page_reply

    @wraps(page_reply)
    def observe_grounding(turn, body):
        rendered, mode = page_reply(turn, body)
        rec.turn["grounding"].append({"mode": mode, "input": body[:2500], "output": rendered[:2500]})
        return rendered, mode

    @wraps(real_run)
    def observe_run(agent, *args, **kwargs):
        run = {"model": agent.model, "start_s": rec.elapsed()}
        rec.turn["agent_runs"].append(run)
        try:
            result = real_run(agent, *args, **kwargs)
            run.update(api_calls=result.get("api_calls", 0), failed=bool(result.get("failed") or not result.get("completed")),
                       answer=(result.get("final_response") or "")[:2500])
            if rec.turn["case"] == "agentsearch":
                run["model_tools"] = [(name, data.get("status")) for name, data in tool_results(result.get("messages", []))]
            return result
        finally:
            run["completed_s"] = rec.elapsed()

    async def dispatch(mid, question):
        await adapter._on_message("C2C_MESSAGE_CREATE", {"id": mid, "content": question, "author": {"user_openid": OWNER}})
        # Include post-delivery callbacks and any media tasks they schedule on this loop.
        for _ in range(3):
            await asyncio.sleep(0)
            while tasks := (set(adapter._background_tasks) | set(modules["chat_media"]._background)):
                await asyncio.gather(*tasks)

    failed = False
    with ExitStack() as stack:
        stack.enter_context(patch.object(AIAgent, "run_conversation", observe_run))
        stack.enter_context(patch.object(modules["chat_media"], "page_reply", observe_grounding))
        for cls, is_async in ((httpx.Client, False), (httpx.AsyncClient, True)):
            stack.enter_context(patch.object(cls, "send", rec.http(cls, is_async)))
        for name, method in {"send": rec.text, "send_typing": AsyncMock(), "_api_request": rec.submission,
                             "_upload_local_file": rec.upload, "_ensure_token": rec.refuse, "connect": rec.refuse,
                             "_download_and_cache": rec.refuse, "_upload_media": rec.refuse,
                             "_wait_for_reconnection": AsyncMock(return_value=True)}.items():
            stack.enter_context(patch.object(adapter, name, method))
        functions = [("public_tools", "_run"), ("research_tools", "run_research"), ("public_pages", "read_page")]
        if "research_flow" in modules:
            functions.extend(("research_flow", name) for name in ("search_and_read", "read_with_fallback"))
        for mod, name in functions:
            original = getattr(modules[mod], name)
            wrapped = rec.instrument_tool(name, original)
            # Include direct function imports already bound by plugin modules.
            for module in tuple(sys.modules.values()):
                if getattr(module, "__name__", "").startswith(package + ".") and getattr(module, name, None) is original:
                    stack.enter_context(patch.object(module, name, wrapped))
        for case in cases:
            turns = []
            for i, question in enumerate(CASES[case]):
                turn = rec.begin(case, i, question)
                turns.append(turn)
                def expired():
                    turn.update(verified=False, error="Per-turn timeout", elapsed_s=rec.elapsed())
                    emit(out, "QA_TURN", turn)
                    os._exit(124)
                timer = Timer(timeout, expired)
                timer.daemon = True
                timer.start()
                try:
                    await dispatch(turn["message_id"], question)
                    turn["elapsed_s"] = rec.elapsed()
                    turn["checks"] = check_turn(case, i, turns)
                    turn["verified"] = True
                except Exception as exc:
                    failed = True
                    turn.update(verified=False, error=f"{type(exc).__name__}: {exc}")
                finally:
                    timer.cancel()
                    turn.setdefault("elapsed_s", rec.elapsed())
                    turn["last_outbox_s"] = max((e["at_s"] for e in turn["outbox_events"]), default=None)
                    turn["model_http_calls"] = sum(h["kind"] == "model" for h in turn["http"])
                    turn["agent_api_calls"] = sum(run.get("api_calls", 0) for run in turn["agent_runs"])
                    emit(out, "QA_TURN", turn)
            emit(out, "QA_RESULT", {"case": case, "verified": all(t["verified"] for t in turns),
                                   "model_http_calls": sum(t["model_http_calls"] for t in turns),
                                   "turns": len(turns), "qq_http_calls": 0, "out": str(out)})
    return not failed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=Path(os.environ.get("HERMES_HOME", "/opt/data")))
    parser.add_argument("--plugin", type=Path)
    parser.add_argument("--case", dest="cases", choices=tuple(CASES), action="append")
    parser.add_argument("--timeout", type=int, default=180, help="hard timeout per incoming message, in seconds")
    parser.add_argument("--out", type=Path, default=Path(tempfile.gettempdir()), help="parent directory for a fresh persistent evidence folder")
    args = parser.parse_args()
    cases = args.cases or ["museum", "python"]
    if args.timeout <= 0 or len(cases) != len(set(cases)):
        parser.error("Choose each case once and a positive timeout")
    if "bundle" in cases:
        cases = ["bundle", *(case for case in cases if case != "bundle")]  # Start this query with an empty conversation.
    args.out.mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix="paimon-chat-evidence-", dir=args.out)).resolve()
    print("QA_ARTIFACTS " + str(out), flush=True)
    with tempfile.TemporaryDirectory(prefix="paimon-research-chat-") as temp:
        home = Path(temp).resolve()
        source = args.home.resolve()
        prepare(source, (args.plugin or source / "plugins/paimon-travel").resolve(), home)
        os.environ["PAIMON_QQ_VOICE_SOCKET"] = str(home / "qa-no-voice.sock")
        worker = [sys.executable, "-B", str(Path(__file__).resolve()), "--qa-worker", str(out), str(args.timeout), *cases]
        result = subprocess.run(worker, timeout=args.timeout * sum(len(CASES[c]) for c in cases) + 90)
        return result.returncode


if __name__ == "__main__":
    if sys.argv[1:2] == ["--qa-worker"]:
        home = Path(os.environ["HERMES_HOME"]).resolve()
        assert home.name.startswith("paimon-research-chat-") and os.environ.get("QQ_ALLOWED_USERS") == OWNER
        if Path("/opt/hermes/run_agent.py").is_file():
            sys.path.insert(0, "/opt/hermes")
        ok = asyncio.run(verify(home, Path(sys.argv[2]), sys.argv[4:], int(sys.argv[3])))
        sys.exit(0 if ok else 1)
    sys.exit(main())
