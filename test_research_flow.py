import importlib
import os
from pathlib import Path
import sys
from threading import Event
from types import ModuleType
import unittest
from unittest.mock import Mock, patch
import httpx


package = ModuleType("_test_research_flow")
package.__path__ = [str(Path(__file__).parent / "release/paimon-travel")]
sys.modules[package.__name__] = package
flow = importlib.import_module(package.__name__ + ".research_flow")


def page(url, *, allowed_urls):
    assert url in allowed_urls
    return {"kind": "read_page", "status": "ok", "text": "An excerpt obtained from this page.",
            "sources": [url], "trust": "untrusted_external_content"}


class ResearchFlowTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(flow, "_lookup_directory", return_value=()))

    def test_topic_cleanup_and_privacy(self):
        for text, expected in (
            ("故宫博物院官网的开放时间怎么写的？给我原文页面。", "故宫博物院 开放时间 官网"),
            ("故宫博物院官网怎么写开放和闭馆时间？给我能核对的原文链接。", "故宫博物院 开放时间 官网"),
            ("查一下故宫博物院的开放时间，官网怎么写的", "故宫博物院 开放时间 官网"),
            ("OpenStreetMap 是什么项目？帮我看看官网怎么介绍，给原文链接。", "OpenStreetMap 官网"),
            ("PostgreSQL 官网怎样介绍这个数据库，有哪些核心特点？请附来源链接。", "PostgreSQL 官网"),
            ("PostgreSQL 自我介绍 官网", "PostgreSQL 官网"), ("PostgreSQL 介绍 官网", "PostgreSQL 官网"),
            ("帮我上网核对一下，Git 官网里 git fetch 和 git pull 有什么区别？把官方出处一并给我。",
             "Git 官网里 git fetch 和 git pull 有什么区别"),
        ):
            self.assertEqual(flow.search_query(text), expected)
        for text in ("查最近 Python 官方发布的稳定版和发布日期", "Python 官网现在推荐的最新稳定版是什么？给我能核对的原文链接。"):
            self.assertTrue(flow.research_tools._PYTHON_RELEASE.search(flow.search_query(text)), flow.search_query(text))
        search = Mock()
        for text in ("查一下我的笔记", "不要联网查 Python 官网", "查一下 API_KEY=private", "查 https://example.org/x", "刚才那个"):
            self.assertEqual(flow.search_and_read("owner", text, search=search)["status"], "invalid")
        search.assert_not_called()
        self.assertIn("索引", flow.search_query("PostgreSQL 索引 介绍 官网"))

    def test_rank_a_standing_policy_before_an_old_notice(self):
        guide = "https://www.dpm.org.cn/Visit.html"
        data = {"status": "ok", "candidates": [
            {"url": "https://www.dpm.org.cn/notice", "title": "故宫博物院关于2022年春节开放时间公告"},
            {"url": "https://dpm.org.cn.example.org/visit", "title": "故宫博物院官方网站"},
            {"url": guide, "title": "导览 - 故宫博物院"},
        ]}
        read = Mock(side_effect=page)
        result = flow.search_and_read("owner", "故宫博物院 开放时间 官网", search=Mock(return_value=data), reader=read)
        self.assertEqual([item["url"] for item in result["pages"]], [guide])
        self.assertEqual((result["pages"][0]["source_type"], read.call_count), ("publisher", 1))
        self.assertNotIn("https://www.dpm.org.cn/notice", result["sources"])
        self.assertEqual(flow._source("故宫博物院", data["candidates"][1])["source_type"], "web")
        self.assertEqual(flow._source("Example", {"url": "https://example.com/"})["source_type"], "publisher_candidate")
        self.assertEqual(flow._source("example.com", {"url": "https://docs.example.com/guide"})["source_type"], "provided")

    def test_extra_discovery_and_exact_read_evidence(self):
        first = "https://www.example.gov/policy"
        other = "https://docs.example.edu/explanation"
        def read(url, **kwargs):
            return {"status": "unavailable", "reason": "http_503"} if url == first else page(url, **kwargs)
        search = Mock(side_effect=[{"status": "ok", "sources": [first]}, {"status": "ok", "sources": [other]}])
        result = flow.search_and_read("owner", "温室气体排放 官网", search=search, reader=read)
        self.assertEqual(search.call_count, 2)
        self.assertNotEqual(search.call_args_list[0], search.call_args_list[1])
        self.assertEqual([item["url"] for item in result["pages"]], [other])
        self.assertEqual([item["status"] for item in result["attempts"]], ["unavailable", "ok"])
        self.assertEqual(result["pages"][0]["source_type"], "institution")
        self.assertEqual(result["coverage"], "page_excerpts")

    def test_known_publisher_retry_reads_only_the_official_domain_first(self):
        handbook = "https://git-scm.com/docs/git-fetch"
        third_party = "https://git-scm.com.example.org/guide"
        search = Mock(side_effect=[{"status": "ok", "sources": [third_party]},
                                   {"status": "ok", "sources": [third_party, handbook]}])
        reader = Mock(side_effect=page)
        result = flow.search_and_read("owner", "Git 官网 远程仓库安全", search=search, reader=reader)
        self.assertTrue(search.call_args.args[-1].endswith("site:git-scm.com"))
        reader.assert_called_once_with(handbook, allowed_urls=(handbook,))
        self.assertEqual([entry["url"] for entry in result["pages"]], [handbook])

    def test_entry_cutoff_requires_a_time_next_to_the_rule(self):
        question = "中国国家博物馆 几点停止入馆"
        self.assertFalse(flow._answers_requested_field(question, "每日 17:00 闭馆。请提前预约。"))
        self.assertTrue(flow._answers_requested_field(question, "16:00 停止入馆，17:00 闭馆。"))
        self.assertTrue(flow._answers_requested_field(question, "16:00\n停止入馆\n17:00\n闭馆。"))

    def test_specific_publisher_guide_precedes_an_unrelated_publisher_homepage(self):
        homepage = "https://www.chnmuseum.cn/"
        guide = "https://www.chnmuseum.cn/cg/"
        search = Mock(return_value={"status": "ok", "sources": [homepage]})
        reader = Mock(return_value={"status": "ok", "sources": [guide], "text": "16:00\n停止入馆"})
        result = flow.search_and_read("owner", "中国国家博物馆官网几点停止入馆", search=search, reader=reader)
        reader.assert_called_once_with(guide, allowed_urls=(guide,))
        self.assertEqual([entry["url"] for entry in result["pages"]], [guide])

    def test_named_command_guides_keep_each_of_the_requested_commands(self):
        guides = list(flow._official_guides("Git git pull git fetch 官方文档"))
        self.assertEqual([row["url"] for row in guides],
                         ["https://git-scm.com/docs/git-pull", "https://git-scm.com/docs/git-fetch"])
        guides = list(flow._official_guides("Python 官方文档 list.append 和 list.extend"))
        self.assertEqual([row["url"] for row in guides],
                         ["https://docs.python.org/3/tutorial/datastructures.html#more-on-lists"])

    def test_factual_request_reads_existing_alternate_with_correct_provenance(self):
        blocked, alternate = "https://first.example.com/notice", "https://second.example.org/info"
        search = Mock(return_value={"status": "ok", "sources": [blocked, alternate]})
        def read(url, **kwargs):
            return {"status": "unavailable", "reason": "http_403"} if url == blocked else page(url, **kwargs)
        result = flow.search_and_read("owner", "新加坡国家图书馆 周末开放时间 官网",
                                      search=search, reader=read, directory=Mock(return_value=[]))
        search.assert_called_once()
        self.assertEqual([(p["url"], p["source_type"]) for p in result["pages"]], [(alternate, "web")])
        self.assertTrue(flow._requires_publisher("请只用官网的开放时间"))

    def test_unrelated_homepage_body_does_not_answer_monday_availability(self):
        home, hours = "https://www.tnm.jp/", "https://www.tnm.jp/calendar"
        rows = {"status": "ok", "sources": [home, hours]}
        def read(url, **kwargs):
            return {"status": "ok", "sources": [url], "text": (
                "News: Exhibition and collection highlights." if url == home else
                "Closed on Mondays. When Monday is a holiday, the museum opens."
            )}
        result = flow.search_and_read("owner", "东京国立博物馆 周一 开放 官网", search=Mock(return_value=rows),
                                      reader=read, directory=Mock(return_value=[]))
        self.assertEqual([p["url"] for p in result["pages"]], [hours])
        self.assertEqual(result["attempts"][0]["reason"], "requested_field_missing")

    def test_empty_provider_does_not_hide_a_known_publisher_or_an_evidenced_directory(self):
        empty = Mock(return_value={"status": "empty", "sources": []})
        home = "https://www.openstreetmap.org/"
        def read(url, **kwargs):
            return {"status": "unavailable", "reason": "http_503"} if url == home else page(url, **kwargs)
        result = flow.search_and_read("owner", "OpenStreetMap 官网", search=empty, reader=read)
        self.assertEqual(result["attempts"][0]["url"], home)
        self.assertIn("https://osmfoundation.org/wiki/FAQ", [row["url"] for row in result["pages"]])
        empty.assert_called_once()
        target = "https://widgets.org/"
        directory = Mock(return_value=({"url": target, "title": "NewProject", "source_type": "publisher_candidate",
                                        "source_basis": "Named directory links project to this website"},))
        result = flow.search_and_read("owner", "NewProject 官网怎样介绍这个项目？", search=empty, directory=directory, reader=page)
        self.assertEqual(result["pages"][0]["url"], target)
        self.assertEqual(result["pages"][0]["source_type"], "publisher_candidate")
        self.assertEqual(directory.call_args.args, ("NewProject",))

    def test_release_discovery_closes_the_stream_before_old_versions(self):
        class Body(httpx.SyncByteStream):
            def __iter__(self):
                yield b'<a class="button" href="/downloads/release/python-3992/">Download Python 3.99.2</a>'.ljust(4096)
                raise AssertionError("historical tail downloaded")
        def respond(request):
            self.assertEqual((request.url.host, request.url.path), ("www.python.org", "/downloads/"))
            self.assertEqual(request.headers.get("Range"), "bytes=0-65535")
            return httpx.Response(200, stream=Body())
        client = httpx.Client(transport=httpx.MockTransport(respond))
        with patch.object(httpx, "Client", return_value=client), patch.dict(os.environ, QQ_ALLOWED_USERS="owner"):
            data = flow.research_tools.run_research("owner", "search", "Python 最新稳定版")
        self.assertEqual(data["sources"], ["https://www.python.org/downloads/release/python-3992/"])

    def test_all_curated_pages_failing_keeps_directory_callable(self):
        directory = Mock(return_value=())
        search = Mock(return_value={"status": "empty", "sources": []})
        reader = Mock(return_value={"status": "unavailable", "reason": "http_503"})
        result = flow.search_and_read("owner", "OpenStreetMap 官网", search=search, reader=reader, directory=directory)
        self.assertEqual(directory.call_args.args, ("OpenStreetMap",))
        self.assertEqual(search.call_count, 2)
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["pages"], [])
        self.assertEqual(len(result["attempts"]), 3)

    def test_python_api_question_never_uses_the_downloads_directory(self):
        empty = Mock(return_value={"status": "empty", "sources": []})
        tutorial = "https://docs.python.org/3/tutorial/datastructures.html#more-on-lists"
        read = Mock(side_effect=page)
        api = flow.search_and_read("owner", "Python list.append 文档", search=empty, reader=read)
        read.assert_called_once_with(tutorial, allowed_urls=(tutorial,))
        self.assertEqual(api["pages"][0]["url"], tutorial)
        good = flow.search_and_read("owner", "Python 下载", search=empty, reader=page)
        self.assertEqual(good["pages"][0]["url"], "https://www.python.org/downloads/")

    def test_direct_failure_is_not_retried_or_sent_to_search_in_strict_mode(self):
        first = "https://docs.example.org/chapter#old"
        same = "https://docs.example.org/chapter#new"
        other = "https://example.edu/guide"
        unrelated = "https://external.org/earlier"
        search, directory = Mock(), Mock()
        read = Mock(side_effect=page)
        result = flow.read_with_fallback("owner", first, allowed_urls=[first, same, other, unrelated], query="topic",
                                         alternatives=[unrelated], provided_alternatives=[same, other],
                                         primary_result={"status": "unavailable", "reason": "http_503"},
                                         only_provided=True, search=search, directory=directory, reader=read)
        read.assert_called_once_with(other, allowed_urls=(other,))
        self.assertEqual(result["pages"][0]["source_type"], "provided")
        self.assertEqual([item["url"] for item in result["attempts"]], [first, other])
        search.assert_not_called()
        directory.assert_not_called()

    def test_only_confirmed_source_body_counts(self):
        url = "https://example.edu/overview"
        search = Mock(return_value={"status": "ok", "sources": [url], "text": "search snippet"})
        for value in ({"status": "ok", "sources": [], "text": "unverified"},
                      {"status": "ok", "sources": [url], "text": "Please verify you are human and then continue."}):
            result = flow.search_and_read("owner", "主题 官网", search=search, reader=Mock(return_value=value))
            self.assertFalse(result["pages"])
            self.assertEqual(result["coverage"], "search_results_only")
            self.assertNotIn("snippet", result["text"])
        unknown = Mock(return_value={"status": "ok", "sources": ["https://elsewhere.com/article"]})
        reader = Mock()
        result = flow.search_and_read("owner", "项目 官网", search=unknown, reader=reader)
        reader.assert_not_called()
        self.assertEqual(result["status"], "unavailable")

    def test_search_and_direct_read_restrictions(self):
        reader, search = Mock(), Mock()
        for url, allowed in (("https://example.com/extra", ["https://example.com/"]),
                             ("https://localhost/x", ["https://localhost/x"])):
            self.assertEqual(flow.read_with_fallback("owner", url, allowed_urls=allowed, query="topic",
                                                     reader=reader, search=search)["status"], "invalid")
        with patch.dict(os.environ, QQ_ALLOWED_USERS="owner"):
            self.assertEqual(flow.search_and_read("wrong", "OpenStreetMap", reader=reader)["status"], "unauthorized")
        search.assert_not_called()
        reader.assert_not_called()

    def test_bounded_wall_time_and_no_second_read_of_same_url(self):
        url = "https://example.edu/overview"
        stop = Event()
        try:
            with patch.object(flow, "_READ_TIME", 0.01):
                result = flow.search_and_read("owner", "project", search=Mock(return_value={"status": "ok", "sources": [url]}),
                                              reader=lambda *args, **kwargs: stop.wait(1))
                self.assertEqual(len(result["attempts"]), 1)
                self.assertEqual(result["attempts"][0]["reason"], "timeout")
        finally:
            stop.set()

    def test_adjacent_hours_and_dates_survive_html_extraction(self):
        html = """<body class="vector-main-menu-pinned-enabled"><div class="x-header"><ul><li>导航</li></ul></div>
          <p>本页公布两季的开馆安排，法定节假日另行公告。</p>
          <div class="tit">旺季</div><div class="list"><div class="li">停止入馆时间：<span>16:00</span></div></div>
          <div class="tit">淡季</div><div class="list"><div class="li">停止入馆时间：<span>15:30</span></div></div></body>"""
        body = flow.public_pages._excerpt(html.encode(), "text/html")
        self.assertNotIn("导航", body)
        self.assertRegex(body, r"(?s)旺季.*停止入馆时间：16:00.*淡季.*停止入馆时间：15:30")


if __name__ == "__main__":
    unittest.main()
