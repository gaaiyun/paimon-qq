"""Offline contract tests; PAIMON_TEST_PUBLIC_SEARCH enables two actual HTTPS queries."""

import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent / "release" / "paimon-travel"))
import research_tools as tools


class ResearchTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, QQ_ALLOWED_USERS="testing", BRAVE_SEARCH_API_KEY="", BRAVE_API_KEY="",
                                     PAIMON_WEB_MWMBL="false"))

    def run_request(self, message):
        kind, payload = tools.classify_research(message)
        return tools.run_research("testing", kind, payload)

    def test_explicit_intent_and_owner(self):
        self.assertEqual(tools.classify_research("帮我上网查一下 Python 最近发布的稳定版，带来源链接"),
                         ("search", "Python 最近发布的稳定版"))
        self.assertEqual(tools.classify_research("跑一下 Python：\n```python\nprint(3)\n```"), ("python", "print(3)"))
        for line in ("我同事让我搜一下月球", "我想学 Python", "你的搜索工具怎么样？", "读一下这段代码"):
            self.assertIsNone(tools.classify_research(line))
        self.assertEqual(tools.run_research("other", "search", "abc")["status"], "unauthorized")
        self.assertEqual(self.run_request("帮我联网查一下 API_KEY=example-value")["status"], "invalid")

    def test_clean_real_links_and_official_version_scope(self):
        self.assertTrue(tools._PYTHON_RELEASE.search("Python 最近发布的稳定版"))
        self.assertFalse(tools._PYTHON_RELEASE.search("Python 最近有哪些新书"))
        xml = """<rss><channel>
        <item><title>Private result</title><link>http://127.0.0.1/x</link></item>
        <item><title>无关的比赛成绩</title><link>https://example.org/scores</link></item>
        <item><title>韦布望远镜项目新闻</title><link>https://example.org/report</link><description>科学进展。</description></item>
        <item><title>韦布望远镜项目新闻</title><link>https://example.org/report?copy=1</link></item>
        <item><title>韦布望远镜观测成果</title><link>https://science.nasa.gov/mission/webb/</link></item>
        </channel></rss>""".encode()
        seen = []
        def respond(request):
            seen.append(request.url)
            return httpx.Response(302 if request.url.host == "so.toutiao.com" else 200, content=xml)
        client = httpx.Client(transport=httpx.MockTransport(respond))
        with patch.object(httpx, "Client", return_value=client):
            result = self.run_request("帮我联网搜一下韦布望远镜")
        self.assertEqual(result["sources"], ["https://example.org/report", "https://science.nasa.gov/mission/webb/"])
        self.assertEqual([url.host for url in seen], ["so.toutiao.com", "cn.bing.com"])
        self.assertEqual(seen[1].params["q"], "韦布望远镜")
        self.assertIn("https://example.org/report", result["text"])

    def test_mixed_query_keeps_a_named_official_result_in_english(self):
        result = tools._ranked_rows("Nintendo Switch 2 屏幕尺寸", [
            ("Nintendo Switch 2 Tech Specs", "https://www.nintendo.com/switch-2/specs", "7.9 inch LCD"),
            ("Nintendo stock quote", "https://finance.example.com/nintendo", "market news"),
        ])
        self.assertEqual([row["url"] for row in result], ["https://www.nintendo.com/switch-2/specs"])

    def test_site_scope_filters_host_without_treating_domain_as_search_text(self):
        site = "https://git-scm.com/docs/git-fetch"
        for query in ("git fetch site:git-scm.com", "site:git-scm.com git fetch"):
            candidates = tools._ranked_rows(query, [
                ("git fetch", "https://git-scm.com.example.org/docs", "git fetch manual"),
                ("git-fetch manual", site, "Download objects and refs from another repository."),
            ])
            self.assertEqual([item["url"] for item in candidates], [site])

    def test_open_index_only_supplies_matched_links_without_its_cached_excerpts(self):
        source = "https://docs.docker.com/reference/cli/docker/compose/up/"
        def respond(request):
            self.assertEqual(request.url.host, "api.mwmbl.org")
            self.assertEqual(request.url.params["q"], "Docker Compose up reference")
            self.assertNotIn("Authorization", request.headers)
            return httpx.Response(200, json={"results": [{"title": "docker compose up", "url": source,
                                                        "content": "search index excerpt"}]})
        client = httpx.Client(transport=httpx.MockTransport(respond))
        with patch.object(httpx, "Client", return_value=client), patch.object(tools, "_bing", return_value=[]), \
                patch.object(tools, "_MWMBL_LAST", float("-inf")), patch.dict(os.environ, PAIMON_WEB_MWMBL="true"):
            result = tools._search("site:docs.docker.com Docker Compose up reference")
        self.assertEqual(result["sources"], [source])
        self.assertNotIn("search index excerpt", result["text"])

    def test_search_card_links_and_empty_or_unavailable(self):
        page = "https://www.dpm.org.cn/Visit.html"
        wrapper = "https://article.zlink.toutiao.com/J4dQM?" + urlencode({"h5_url": page})
        href = "/search/jump?" + urlencode({"url": wrapper})
        html = f"""<a href="{href}" class="l-card-title">故宫博物院<em>参观导览</em></a>
                   <a href="{href}" class="l-container">故宫博物院参观时段和开放时间。</a>
                   <a href="/search/jump?url=http://localhost/x" class="l-card-title">故宫博物院</a>"""
        with patch.object(tools, "_get", return_value=html.encode()) as get:
            result = self.run_request("帮我查一下故宫博物院开放时间")
        self.assertEqual(result["sources"], [page])
        self.assertIn("参观时段", result["text"])
        self.assertEqual(get.call_count, 1)
        unrelated = [("无关网页", "https://example.org/abc", "无关摘要")]
        with patch.object(tools, "_toutiao", return_value=unrelated), patch.object(tools, "_bing", return_value=[]):
            self.assertEqual(self.run_request("搜一下 OpenStreetMap")["status"], "empty")
        with patch.object(tools, "_get", side_effect=ValueError("source error")):
            self.assertEqual(self.run_request("搜一下 OpenStreetMap")["status"], "unavailable")

    def test_public_requests_private_and_missing_subjects(self):
        for verb in ("查一下", "帮我查", "查查", "搜搜", "请查询", "帮忙找一下"):
            self.assertEqual(tools.classify_research(verb + "光合作用"), ("search", "光合作用"))
        for query in ("帮我联网查一下", "联网搜索", "查一下这个", "上网搜一下，给来源", "搜一下故宫但不要联网",
                      "查一下我的培训笔记", "查下刚发的附件", "查一下我周一的日程"):
            with self.subTest(query=query):
                self.assertIsNone(tools.classify_research(query))
        with patch.object(httpx, "Client", side_effect=AssertionError("private query left machine")):
            for message in ("搜一下我的收件箱", "联网查一下联系电话 13812345678", "搜索 API_KEY=secret-example"):
                self.assertEqual(self.run_request(message)["status"], "invalid")

    def test_optional_brave_uses_fixed_host_and_keeps_key_out_of_fallback(self):
        def respond(request):
            calls.append((request.url.host, request.headers.get("X-Subscription-Token")))
            if request.url.host == "api.search.brave.com":
                self.assertEqual(request.url.path, "/res/v1/web/search")
                self.assertEqual(request.url.params["q"], "OpenStreetMap")
                self.assertNotIn("test-only", str(request.url))
                if limited:
                    return httpx.Response(429)
                return httpx.Response(200, json={"web": {"results": [
                    {"title": "<b>OpenStreetMap</b>", "url": "https://www.openstreetmap.org/",
                     "description": "OpenStreetMap is a map of the world."}]}})
            if request.url.host == "so.toutiao.com":
                return httpx.Response(302, headers={"Location": "https://example.org/"})
            return httpx.Response(200, content=b"<rss><channel><item><title>OpenStreetMap wiki</title>"
                                  b"<link>https://wiki.openstreetmap.org/</link></item></channel></rss>")

        with patch.dict(os.environ, BRAVE_SEARCH_API_KEY="test-only"):
            for limited, expected_url in ((False, "https://www.openstreetmap.org/"),
                                          (True, "https://wiki.openstreetmap.org/")):
                calls = []
                client = httpx.Client(transport=httpx.MockTransport(respond))
                with patch.object(httpx, "Client", return_value=client):
                    result = self.run_request("联网搜索 OpenStreetMap")
                self.assertEqual(result["sources"], [expected_url])
                self.assertEqual(calls[0], ("api.search.brave.com", "test-only"))
                self.assertEqual(calls[1:], [("cn.bing.com", None)] if limited else [])

    def test_conversational_routes_preserve_query_and_code_verbatim(self):
        self.assertEqual(tools.classify_research("派蒙，你能幫我上網搜一下 香港學校，附上來源連結"),
                         ("search","香港學校"))
        self.assertEqual(tools.classify_research("幫我執行這段 Python：print('這是原碼')"),
                         ("python", "print('這是原碼')"))
        self.assertTrue(tools.asks_capabilities("你現在能聯網搜索嗎？"))
        self.assertTrue(tools.asks_capabilities("所以你并没有真正的搜索是吗？"))
        for question in ("你现在有什么能力", "派蒙，妳現在會幫我做什麼？", "你有哪些本领啊"):
            self.assertTrue(tools.asks_overview(question))
        self.assertFalse(tools.asks_overview("你能帮我做什么菜？"))
        self.assertEqual(tools.classify_research("幫我查一下 Python 官網"), ("search","Python 官網"))
        self.assertIsNone(tools.classify_research("帮我查一下我的培训笔记"))
        self.assertIsNone(tools.classify_research("你能联网搜索吗？"))

    def test_natural_capability_questions_keep_actions_and_quotations_out(self):
        for text, topic in (
            ("你好你现在可以干什么了", "overview"), ("派蒙，妳現在可以幹些什麼？", "overview"),
            ("怎么还是不具备网络搜索能力啊？", "web"), ("你有网页搜索能力吗？", "web"),
            ("你为什么不能联网？", "web"),
            ("你现在应该是能联网的吧？", "web"), ("妳現在應該是能聯網的吧？", "web"),
            ("可不可以上网查资料？", "web"), ("你能發語音嗎？", "voice"), ("你会用语音回答吗", "voice"),
            ("你能读取附件吗", "file"), ("你可以运行 Python 吗", "code"),
            ("你能帮我查天气吗", None), ("帮我上网查一下故宫开门时间", None),
            ("你能给我发条语音吗", None), ("你才说不能联网，怎么回事？", None),
            ("朋友说「你能联网吗」是什么意思", None), ("能联网吗？顺便查上海天气", None),
        ):
            with self.subTest(text=text):
                self.assertEqual(tools.capability_topic(text), topic)

    @unittest.skipUnless(sys.platform.startswith("linux"), "kernel sandbox runs on Linux")
    def test_real_calculations(self):
        for request, output in [
            ("用 Python 算一下前 100 个偶数的平方和", "1353400"),
            ("用 Python 计算这组数 4,8,12 的平均数和中位数", "median = 8"),
            ("运行 Python：import math, statistics\na = []\nfor i in range(4):\n    a.append(i * i)\nprint(math.sqrt(25), statistics.mean(a))", "5.0 3.5"),
            ("运行 Python：sum([2, 4, 7])", "13"),
        ]:
            with self.subTest(request=request):
                result = self.run_request(request)
                self.assertEqual(result["status"], "ok", result)
                self.assertIn(output, result["text"])

    @unittest.skipUnless(sys.platform.startswith("linux"), "kernel sandbox runs on Linux")
    def test_permissions_and_resource_limits(self):
        for source in ("import socket", "import os", "open('example-file')"):
            self.assertEqual(tools._python(source)["status"], "error")
        for source in ("while True: pass", "print('x' * 40000)", "a = [0] * 200000000"):
            with self.subTest(source=source):
                self.assertEqual(tools._python(source)["status"], "limited")
        self.assertEqual(tools._python("math.unknown(")["status"], "error")

    @unittest.skipUnless(os.environ.get("PAIMON_TEST_PUBLIC_SEARCH") == "1", "public network test is opt-in")
    def test_actual_public_search(self):
        official = self.run_request("帮我上网查一下 Python 最近发布的稳定版，带来源链接")
        self.assertEqual(official["status"], "ok", official)
        self.assertRegex(official["sources"][0], r"^https://www\.python\.org/downloads/release/python-\d+/$")
        general = self.run_request("联网搜索 OpenStreetMap")
        self.assertEqual(general["status"], "ok", general)
        self.assertTrue(all(tools._public_link(url) for url in general["sources"]))
        self.assertIn("OpenStreetMap", general["text"])


if __name__ == "__main__":
    unittest.main()
