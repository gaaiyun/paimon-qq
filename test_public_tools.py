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
            with patch.object(tools.research_tools, "run_research", return_value={"status":"ok"}) as work:
                self.assertEqual(json.loads(tools._run("paimon_web_search", {"topic":"私聊中未提及的内容"}))["status"],"unavailable")
                self.assertEqual(json.loads(tools._run("paimon_web_search", {"topic":"OpenStreetMap"}))["status"],"ok")
                work.assert_called_once_with("owner","search","OpenStreetMap")

    def test_search_can_rephrase_without_becoming_a_private_data_query(self):
        text = "OpenStreetMap 的官方网站对这个项目怎么介绍？"
        self.assertEqual(tools._search_terms("OpenStreetMap official website introduction", text), "OpenStreetMap 官网")
        self.assertEqual(tools._search_terms("OpenStreetMap 官方网站 项目介绍", text), "OpenStreetMap 官网")
        self.assertEqual(tools._search_terms("其他联系人名字",text), "")
        self.assertEqual(tools._search_terms("故宫博物院开放时间", "故宫博物院这周末的开放时间？"), "故宫博物院 开放时间")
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
                patch.object(media, "bound_tool_turn", return_value=SimpleNamespace(search_urls=())), \
                patch.object(pages, "read_page", return_value={"status":"ok"}) as read:
            self.assertEqual(json.loads(tools._run("paimon_read_page", {"url":url}))["status"], "ok")
            read.assert_called_once_with(url, allowed_urls=(url,))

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
        turn = SimpleNamespace(search_urls=links, latest_search_urls=links)
        with patch.object(media, "bound_public_request", return_value=("owner", "核对官网")), \
                patch.object(media, "bound_tool_turn", return_value=turn), \
                patch.object(pages, "read_page", return_value={"status":"empty"}) as read:
            self.assertEqual(json.loads(tools._run("paimon_read_page", {"source_index": 2}))["status"], "empty")
            for i in (0, 3, True):
                self.assertEqual(json.loads(tools._run("paimon_read_page", {"source_index": i}))["status"], "unavailable")
            read.assert_called_once_with(links[1], allowed_urls=links)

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
