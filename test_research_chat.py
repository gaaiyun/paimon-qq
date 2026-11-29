import importlib
import os
from pathlib import Path
import sys
from types import ModuleType
import unittest
from unittest.mock import patch


package = ModuleType("_test_research_chat")
package.__path__ = [str(Path(__file__).parent / "release/paimon-travel")]
sys.modules[package.__name__] = package
chat = importlib.import_module(package.__name__ + ".research_chat")


class ResearchChatTest(unittest.TestCase):
    def test_normal_and_private_messages_stay_out_of_web_search(self):
        for msg in ("旅行者回来了", "刚才谢谢你听我说", "我最近面试挺累的", "那我的面试是哪天？",
                    "不用联网，听我说", "如果我说查一下股票是什么意思", "我的工作不会在网上公布"):
            self.assertIsNone(chat.request(msg,"test"),msg)

    def test_followup_and_export_use_last_read_data(self):
        url = "https://example.org/info"
        page = {"status":"ok","url":url,"sources":[url],"title":"Demo 3.15.2",
                "text":"Demo 3.15.2\nRelease date: Oct. 25, 2026\nOfficial release notes for Demo 3.15.2."}
        with patch.dict(os.environ,QQ_ALLOWED_USERS="test"):
            chat.research_export.record("test","test","query1",{"kind":"search","status":"ok","pages":[page]})
            self.assertEqual(chat.request("那它的发布日期是哪天？","test")[0],"followup")
            method = "刚才那条提到发布日期。你会怎么帮我查到官网，又该怎么让你发语音？"
            self.assertFalse(chat.is_followup(method, chat.research_export.recent("test","test")))
            self.assertIsNone(chat.request(method,"test"))
            self.assertEqual(chat.request("具体发布日期是哪天？","test")[0],"followup")
            self.assertEqual(chat.request("那 PostgreSQL 官网的最新稳定版呢？","test")[0],"search")
            self.assertEqual(chat.request("那故宫博物院官网开放时间呢？","test")[0],"search")
            self.assertIn("2026-10-25",chat.render(chat.research_export.recent("test","test"),"发布日期是哪天？",followup=True))
            self.assertEqual(chat.request("把刚才查到的数据整理成 CSV 文件发给我","test")[0],"export")
            self.assertIsNone(chat.request("那我的生日是哪天？","test"))
            self.assertIsNone(chat.request("那它的发布日期是哪天？","other"))

    def test_new_question_and_file_are_one_plan(self):
        plan = chat.request("查一下 Python 最新稳定版，再把查到的数据整理成 CSV 文件发给我。","test")
        self.assertEqual(plan[0],"search")
        self.assertTrue(plan[-1])
        self.assertIn("Python",plan[1])

    def test_explicitly_reusing_the_previous_site_keeps_source_and_export(self):
        url = "https://duckdb.org/docs/stable/guides/sql_features/asof_join"
        page = {"status": "ok", "url": url, "sources": [url], "title": "DuckDB ASOF JOIN",
                "text": "AsOf Join can find a value at a specific point in time.\nIt compares data ordered by timestamp."}
        with patch.dict(os.environ, QQ_ALLOWED_USERS="test"):
            chat.research_export.record("test", "test", "query-asof",
                                        {"kind": "search", "status": "ok", "query": "DuckDB ASOF JOIN", "pages": [page]})
            question = "那 ASOF JOIN 是怎么给时间戳找匹配的？沿用刚才的官网。"
            self.assertEqual(chat.request(question, "test")[0], "followup")
            self.assertIn(url, chat.render(chat.research_export.recent("test", "test"), question, followup=True))
            self.assertEqual(chat.request("把刚才查到的信息和来源链接整理成 CSV 文件发给我。", "test")[0], "export")
            self.assertEqual(chat.request("那再查一下东京国立博物馆官网的开放时间。", "test")[0], "search")

    def test_web_and_voice_method_is_distinct_from_actions_and_open_discussion(self):
        q = "刚才明明说只能聊天。我想搞清楚：要核对一个景点的开放时间，你会怎么帮我；要我收到你的声音，又该怎么开口？这次只用文字解释。"
        self.assertTrue(chat.asks_web_and_voice_method(q))
        self.assertFalse(chat.asks_web_and_voice_method(q + "顺便查一下故宫。"))
        self.assertFalse(chat.asks_web_and_voice_method("你会怎么帮我分清什么时候聊、什么时候查官网？"))
        self.assertFalse(chat.asks_web_and_voice_method("朋友引用「" + q + "」来造句。"))

    def test_cutoff_reply_keeps_the_season_attached_to_the_later_time(self):
        page = {"url": "https://example.org/visit", "text": (
            "16:00\n停止入馆\n17:00\n闭馆时间\n"
            "观众需求高峰期6月1日至10月31日延长开放至17:30（16:30停止入馆）。"
        )}
        answer = chat.render({"pages": [page]}, "现在几点停止入馆？")
        self.assertIn("停止入馆 16:00", answer)
        self.assertIn("6月1日至10月31日：停止入馆 16:30", answer)
        self.assertNotIn("闭馆时间 17:00", answer)

    def test_preference_discussion_references_only_a_named_verified_page(self):
        q = "你会怎么帮我分清什么时候只聊聊？拿刚才查故宫和听晚安这两件事说说。"
        page = {"url":"https://www.dpm.org.cn/Visit.html", "title":"故宫博物院", "text":"开放时间：8:30。"}
        with patch.object(chat.research_export, "recent", return_value={"pages":[page]}) as recent:
            example = chat.previous_method_example("test", q)
            self.assertEqual(example["subject"],"故宫")
            self.assertIsNone(chat.previous_method_example("test", q.replace("故宫","天坛")))
        wrong = "我要是真去查，就知道故宫9:00到17:00都开放，周一到周日都开。"
        grounded = chat.preference_reply_with_source(example, wrong, q)
        self.assertIn(page["url"], grounded)
        self.assertNotIn("9:00", grounded)
        self.assertEqual(chat.preference_reply_with_source(None, wrong, q), wrong)
        self.assertEqual(chat.preference_reply_with_source(example,"你想聊时我就听。",q),"你想聊时我就听。")
