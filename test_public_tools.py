from pathlib import Path
import importlib
import json
import sys
import os
import tempfile
from types import ModuleType
import unittest
from unittest.mock import patch


package = ModuleType("_test_public_lookup")
package.__path__ = [str(Path(__file__).parent / "release/paimon-travel")]
sys.modules[package.__name__] = package
tools = importlib.import_module(package.__name__ + ".public_tools")
persona = importlib.import_module(package.__name__ + ".persona")


class PublicLookupTest(unittest.TestCase):
    def test_real_user_question_and_scoped_variants(self):
        self.assertEqual(tools.quote_request("查一下最近的股票指数点数"), ())
        self.assertEqual(tools.quote_request("那道指呢？"), ("usDJI",))
        self.assertEqual(tools.quote_request("今天美股三大指数怎么样"), ("usDJI", "usINX", "usIXIC"))
        for text in ("不用查上证指数", "解释什么是股票指数", "翻译「查一下最近的股票指数点数」", "上证指数去年多少点"):
            self.assertIsNone(tools.quote_request(text))

    def test_native_tools_require_a_verified_owner_and_public_query(self):
        module = importlib.import_module(package.__name__ + ".chat_media")
        with patch.object(module, "bound_public_request", return_value=None):
            self.assertEqual(json.loads(tools._run("paimon_market_quotes", {"symbols": []}))["status"],"unavailable")
        with patch.object(module, "bound_public_request", return_value=("owner", "OpenStreetMap 在哪里下载地图？")):
            with patch.object(tools.research_flow, "search_and_read", return_value={"status":"ok"}) as work:
                self.assertEqual(json.loads(tools._run("paimon_web_search", {"topic":"私聊中未提及的内容"}))["status"],"unavailable")
                self.assertEqual(json.loads(tools._run("paimon_web_search", {"topic":"OpenStreetMap"}))["status"],"ok")
                work.assert_called_once_with("owner","OpenStreetMap")

    def test_search_can_rephrase_without_becoming_a_private_data_query(self):
        text = "OpenStreetMap 的官方网站对这个项目怎么介绍？"
        self.assertEqual(tools._search_terms("OpenStreetMap official website introduction", text), "OpenStreetMap 官网")
        self.assertEqual(tools._search_terms("OpenStreetMap 官方网站 项目介绍", text), "OpenStreetMap 官网")
        self.assertEqual(tools._search_terms("其他联系人名字",text), "")
        self.assertEqual(tools._search_terms("故宫博物院开放时间", "故宫博物院这周末的开放时间？"), "故宫博物院 开放时间")
        self.assertEqual(tools._search_terms("git fetch vs git pull difference site:git-scm.com",
                                             "Git 官网里 git fetch 和 git pull 有什么区别？"),
                         "git fetch git pull 官网")
        self.assertIn("最新稳定版", tools._search_terms("Python latest stable release",
                                                   "Python 最近发布的稳定版是哪一个？"))
        for proposed in ("Python", "Python latest stable version site:python.org"):
            query = tools._search_terms(proposed, "Python 最近发布的稳定版？请读 Python 官网发布说明。")
            self.assertTrue(tools.research_tools._PYTHON_RELEASE.search(query), query)

    def test_stale_model_quotes_do_not_become_facts(self):
        text = "上证指数约3340点。我目前没有实时联网搜索能力。"
        original = [{"role":"user","content":"指数多少？"},{"role":"assistant","content":text}]
        view = persona.conversation_view(original)
        self.assertNotIn("3340", view[1]["content"])
        self.assertEqual(original[1]["content"], text)

    def test_owner_can_provide_the_page_to_read_directly(self):
        from types import SimpleNamespace
        media = importlib.import_module(package.__name__ + ".chat_media")
        pages = importlib.import_module(package.__name__ + ".public_pages")
        url = "https://docs.python.org/3/tutorial/?topic=lists"
        message = f"读一下这个网页（{url}），它怎么介绍列表的？"
        self.assertEqual(tools.message_links(message), (url,))
        self.assertTrue(tools._RESTRICT.search(r"请看 G:\private 和网页"))
        with patch.object(media, "bound_public_request", return_value=("owner", message)), \
                patch.object(media, "bound_tool_turn", return_value=SimpleNamespace(search_urls=(),request_text=message,page_evidence=())), \
                patch.object(pages, "read_page", return_value={"status":"ok","sources":[url],"text":"文档说明列表的方法。"}) as read:
            self.assertEqual(json.loads(tools._run("paimon_read_page", {"url":url}))["status"], "ok")
            self.assertEqual(read.call_args.args[0],url)
            self.assertIn(url,read.call_args.kwargs["allowed_urls"])

    def test_explicit_single_source_and_failed_url_do_not_trigger_network_again(self):
        from types import SimpleNamespace
        media = importlib.import_module(package.__name__ + ".chat_media")
        url = "https://docs.python.org/3/"
        other = "https://www.python.org/"
        question = "只按这个原页 " + url + " 分析"
        turn = SimpleNamespace(search_urls=(url, other), request_text=question)
        failure = {"status": "unavailable", "reason": "timeout", "sources": []}
        with patch.object(media, "bound_public_request", return_value=("owner", question)), \
                patch.object(media, "bound_tool_turn", return_value=turn), \
                patch.object(media, "linked_sources_only", return_value=(url,)), \
                patch.object(media, "linked_read_status", return_value=failure), \
                patch.object(tools.research_flow, "read_with_fallback") as read, \
                patch.object(tools.research_flow, "search_and_read") as search:
            self.assertEqual(json.loads(tools._run("paimon_read_page", {"url": url})), failure)
            for name, args in (("paimon_web_search", {"topic": "Python"}), ("paimon_read_page", {"url": other})):
                self.assertEqual(json.loads(tools._run(name, args))["status"], "unavailable")
            read.assert_not_called()
            search.assert_not_called()

    def test_search_continuity_is_limited_to_the_bound_chat(self):
        history = importlib.import_module(package.__name__ + ".search_history")
        with patch.dict(os.environ, QQ_ALLOWED_USERS="owner-a"):
            history.record("owner-a", "Python", ["https://www.python.org/"])
            self.assertEqual(history.previous("owner-a", "刚才第一条的原文呢？")[1], ("https://www.python.org/",))
            self.assertEqual(history.previous("other", "刚才第一条"), ("", ()))
            self.assertEqual(history.previous("owner-a", "今天吃什么？"), ("", ()))
            with patch.object(history, "monotonic", return_value=10**15):
                self.assertEqual(history.previous("owner-a","刚才第一条"), ("", ()))

    def test_selects_an_actual_ranked_result_from_the_last_search(self):
        from types import SimpleNamespace
        media = importlib.import_module(package.__name__ + ".chat_media")
        pages = importlib.import_module(package.__name__ + ".public_pages")
        links = ("https://docs.python.org/3/", "https://www.python.org/downloads/")
        turn = SimpleNamespace(search_urls=links, latest_search_urls=links, request_text="核对官网")
        with patch.object(media, "bound_public_request", return_value=("owner", "核对官网")), \
                patch.object(media, "bound_tool_turn", return_value=turn), \
                patch.object(tools.research_flow, "read_with_fallback", return_value={"status":"empty"}) as read:
            self.assertEqual(json.loads(tools._run("paimon_read_page", {"source_index": 2}))["status"], "empty")
            for i in (0, 3, True):
                self.assertEqual(json.loads(tools._run("paimon_read_page", {"source_index": i}))["status"], "unavailable")
            read.assert_called_once_with("owner",links[1], allowed_urls=links, query="", alternatives=links)
            read.reset_mock()
            self.assertEqual(json.loads(tools._run("paimon_read_page", {"url": links[0], "source_index": 2}))["status"], "empty")
            self.assertEqual(json.loads(tools._run("paimon_read_page", {"url": "https://example.org/", "source_index": 2}))["status"], "invalid")
            read.assert_called_once_with("owner",links[0], allowed_urls=links, query="", alternatives=links)

    def test_repeat_search_reuses_current_turn_sources_only(self):
        from types import SimpleNamespace
        media = importlib.import_module(package.__name__ + ".chat_media")
        owner, query, url = "repeat-owner", "PostgreSQL 官网", "https://www.postgresql.org/"
        turn = SimpleNamespace(event_id="event-1", request_text=query)
        page = {"status":"ok", "url":url, "sources":[url], "text":"PostgreSQL is an open source relational database."}
        with patch.dict(os.environ, QQ_ALLOWED_USERS=owner), \
                patch.object(media, "bound_public_request", return_value=(owner, query)), \
                patch.object(media, "bound_tool_turn", return_value=turn), \
                patch.object(tools.research_flow, "search_and_read", return_value={"kind":"search","status":"empty","sources":[]}) as lookup:
            tools.research_export.record(owner, owner, turn.event_id,
                                         {"kind":"search","status":"ok","query":query,"pages":[page]})
            reply = json.loads(tools._run("paimon_web_search", {"topic":query}))
            self.assertEqual(reply["sources"], [url])
            self.assertEqual(reply["pages"][0]["text"], page["text"])
            lookup.assert_not_called()
            turn.event_id = "event-2"
            self.assertEqual(json.loads(tools._run("paimon_web_search", {"topic":query}))["status"], "empty")
            lookup.assert_called_once()

    def test_attachment_and_personal_tools_are_scoped(self):
        from types import SimpleNamespace
        media = importlib.import_module(package.__name__ + ".chat_media")
        files = importlib.import_module(package.__name__ + ".chat_files")
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, QQ_ALLOWED_USERS="owner-a"):
            home = Path(tmp)
            constants = SimpleNamespace(get_hermes_home=lambda:home)
            gateway = SimpleNamespace(get_document_cache_dir=lambda:home)
            doc = "doc_001122aabbcc_清单.csv"
            (home / doc).write_text("产品,数量\n橘子,39\n",encoding="utf8")
            files.process(home, home, "owner-a", "received", doc)
            msg = SimpleNamespace(owner="owner-a",request_text="看看这份清单的数据",event_id="evt")
            with patch.dict(sys.modules, {"hermes_constants":constants, "gateway.platforms.base":gateway}), patch.object(media, "bound_tool_turn", return_value=msg):
                result = json.loads(tools._run("paimon_attachment", {"operation":"read"}))
                self.assertEqual(result["status"],"ok")
                self.assertIn("橘子,39",result["text"])
                msg.request_text = "今天喝茶"
                self.assertNotEqual(json.loads(tools._run("paimon_attachment", {"operation":"read"}))["status"],"ok")
                self.assertNotEqual(json.loads(tools._run("paimon_local_document", {"topic":"人事档案"}))["status"],"ok")
